// The engine sidecar's lifecycle: spawn on a reserved loopback port with a generated token,
// capture its output, report its status to the webview, stop it for real, restart it.

use super::*;

/// How many of the sidecar's most recent output lines we keep for the UI.
///
/// Bounded on purpose: the engine logs every request, so an unbounded buffer in a long-lived
/// desktop session is a slow memory leak. 200 lines is enough to carry a Python traceback plus
/// the startup banner that precedes it, which is what a user actually needs to see.
pub(crate) const LOG_CAPACITY: usize = 200;

/// The one event the Rust side emits to the webview. The UI subscribes with
/// `window.__TAURI__.event.listen(ENGINE_STATUS_EVENT, ...)` — the ONLY event permission this app
/// grants is `core:event:allow-listen`, which the drag-and-drop wiring already needed.
pub(crate) const ENGINE_STATUS_EVENT: &str = "engine-status";

/// How long we give the engine to stop by itself after SIGTERM, before SIGKILL.
///
/// Python's default SIGTERM disposition tears the interpreter down immediately, so what we are
/// waiting for is process teardown, not a graceful drain — tens of milliseconds in practice.
/// 1.5s is a wide margin for a loaded laptop and is deliberately BELOW the engine's own
/// `CG_PARENT_PID` watchdog poll (2s, `desktop/sidecar.py`): if our ladder were the slower of the
/// two, the watchdog would always be what actually stopped the engine and this code would be
/// decoration.
pub(crate) const ENGINE_STOP_GRACE: Duration = Duration::from_millis(1500);

/// How often, inside that grace window, we re-check whether the child is gone. The check is a
/// read of our own in-memory status (the output pump writes it when `Terminated` arrives), so it
/// costs no syscall and can be tight.
pub(crate) const ENGINE_STOP_POLL: Duration = Duration::from_millis(25);

/// How long we pause after a SIGKILL before letting a replacement engine start.
///
/// Only on the escalated path, and only because SIGKILL is the case where the process we killed
/// is NOT necessarily the process holding the lock — see `stop_process` for why.
pub(crate) const ENGINE_STOP_SETTLE: Duration = Duration::from_millis(400);


/// A bounded, most-recent-wins view of what the sidecar printed.
///
/// The engine writes its startup failures to stdout/stderr in prose meant for a human ("port
/// 51234 is already in use", a migration error, a Kùzu lock held by another process). Before this
/// existed, the `Receiver` those lines arrive on was dropped on the floor at spawn, so every one
/// of those messages was discarded and a failed start looked identical to a hung one.
pub(crate) struct LogBuffer {
    pub(crate) lines: VecDeque<String>,
    /// How many lines fell off the front. Reported in `snapshot` so the panel cannot pretend the
    /// first line it shows is the beginning of the story.
    pub(crate) dropped: usize,
}

impl LogBuffer {
    pub(crate) fn new() -> Self {
        LogBuffer { lines: VecDeque::new(), dropped: 0 }
    }

    pub(crate) fn push_line(&mut self, line: impl Into<String>) {
        self.lines.push_back(line.into());
        while self.lines.len() > LOG_CAPACITY {
            self.lines.pop_front();
            self.dropped += 1;
        }
    }

    /// Record a raw chunk of child output.
    ///
    /// The shell plugin already splits on newlines, but it is configured by a `raw_out` flag we
    /// do not control from here, and a raw chunk would otherwise become one enormous "line".
    /// Splitting again is idempotent for the split case and correct for the raw one.
    pub(crate) fn push_chunk(&mut self, bytes: &[u8]) {
        // Lossy on purpose: a mojibake byte in a traceback must not cost us the traceback.
        let text = String::from_utf8_lossy(bytes);
        for line in text.split('\n') {
            let line = line.trim_end_matches('\r');
            if line.is_empty() {
                continue;
            }
            self.push_line(line);
        }
    }

    /// Drop everything. Called when a NEW engine starts: the panel shows the current engine's
    /// output, not a pile from previous lives that no longer explains anything.
    pub(crate) fn clear(&mut self) {
        self.lines.clear();
        self.dropped = 0;
    }

    pub(crate) fn snapshot(&self) -> Vec<String> {
        let mut out = Vec::with_capacity(self.lines.len() + 1);
        if self.dropped > 0 {
            out.push(format!(
                "… {} earlier line(s) not shown — this is the most recent {LOG_CAPACITY}",
                self.dropped
            ));
        }
        out.extend(self.lines.iter().cloned());
        out
    }
}

/// What the app believes about its engine right now.
///
/// `Starting` is not a cosmetic state: the sidecar takes seconds to bind on a cold start, so
/// "not answering yet" and "dead" must be distinguishable or the UI would cry wolf on every boot.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum EngineStatus {
    Starting,
    Running,
    Stopped { detail: String },
}

impl EngineStatus {
    pub(crate) fn name(&self) -> &'static str {
        match self {
            EngineStatus::Starting => "starting",
            EngineStatus::Running => "running",
            EngineStatus::Stopped { .. } => "stopped",
        }
    }

    pub(crate) fn detail(&self) -> String {
        match self {
            EngineStatus::Starting => "The engine is starting.".to_string(),
            EngineStatus::Running => "The engine is running.".to_string(),
            EngineStatus::Stopped { detail } => detail.clone(),
        }
    }
}

/// Where our sidecar lives and whether it is alive.
///
/// `generation` is the load-bearing field. A restart spawns a NEW child on a NEW port while the
/// old child's output pump is still draining; without a generation, the dead child's `Terminated`
/// event would arrive a moment later and knock the freshly-started engine straight back into the
/// stopped state — a restart that visibly fails for no reason. Every report from a pump carries
/// the generation it was spawned for and is ignored if it is no longer the current one.
pub(crate) struct EngineState {
    pub(crate) port: u16,
    pub(crate) token: String,
    pub(crate) generation: u64,
    pub(crate) status: EngineStatus,
}

impl EngineState {
    pub(crate) fn new() -> Self {
        EngineState {
            port: 0,
            token: String::new(),
            generation: 0,
            status: EngineStatus::Stopped { detail: "The engine has not started yet.".to_string() },
        }
    }

    /// A new child has been spawned. Returns the generation the caller's pump must report under.
    pub(crate) fn note_started(&mut self, port: u16, token: String) -> u64 {
        self.generation += 1;
        self.port = port;
        self.token = token;
        self.status = EngineStatus::Starting;
        self.generation
    }

    /// The engine answered a request, so it is up. Only ever promotes `Starting` — a reply that
    /// raced a crash report must not resurrect a stopped engine.
    pub(crate) fn note_reachable(&mut self) {
        if self.status == EngineStatus::Starting {
            self.status = EngineStatus::Running;
        }
    }

    /// A child exited. Ignored (returns false) when it is a superseded generation's child.
    pub(crate) fn note_exit(&mut self, generation: u64, detail: String) -> bool {
        if generation != self.generation {
            return false;
        }
        self.status = EngineStatus::Stopped { detail };
        true
    }

    /// We never got a child at all. Bumps the generation so nothing stale can revive us.
    pub(crate) fn note_failed_to_start(&mut self, detail: String) {
        self.generation += 1;
        self.status = EngineStatus::Stopped { detail };
    }
}

/// What we need to reach our own sidecar. `child` is the ONLY handle we may ever kill — a server
/// we merely discovered belongs to someone else, and killing it would take down another app's
/// engine or the user's own `canongraph serve`.
pub(crate) struct Engine {
    pub(crate) state: Mutex<EngineState>,
    pub(crate) child: Mutex<Option<CommandChild>>,
    pub(crate) log: Mutex<LogBuffer>,
    /// Guards against two restarts overlapping. Two in flight could each spawn a child while only
    /// one handle survives in `child`, orphaning an engine that still holds the Kùzu writer lock.
    pub(crate) restarting: AtomicBool,
}

impl Engine {
    pub(crate) fn new() -> Self {
        Engine {
            state: Mutex::new(EngineState::new()),
            child: Mutex::new(None),
            log: Mutex::new(LogBuffer::new()),
            restarting: AtomicBool::new(false),
        }
    }
}

/// What the UI is told, both as the `engine-status` event payload and as `cg_engine_status`'s
/// return value. `log` is untrusted text (it may contain the user's own file paths) — the UI puts
/// it on the page with `textContent`, never `innerHTML`.
#[derive(Clone, serde::Serialize)]
pub(crate) struct EngineStatusPayload {
    pub(crate) status: &'static str,
    pub(crate) detail: String,
    pub(crate) log: Vec<String>,
}

pub(crate) fn status_payload(engine: &Engine) -> EngineStatusPayload {
    let status = lock(&engine.state).status.clone();
    EngineStatusPayload {
        status: status.name(),
        detail: status.detail(),
        log: lock(&engine.log).snapshot(),
    }
}

/// Push the current status to the webview.
///
/// Best-effort by design: during `setup` no webview exists yet, so this emit reaches nobody. That
/// is exactly why `cg_engine_status` exists and why the UI asks for the status on boot instead of
/// only waiting for events — a sidecar that fails to spawn does so before anything can listen.
pub(crate) fn emit_status(app: &tauri::AppHandle) {
    if let Some(engine) = app.try_state::<Engine>() {
        let _ = app.emit(ENGINE_STATUS_EVENT, status_payload(&engine));
    }
}

/// Turn a child's exit into a sentence a user can act on.
pub(crate) fn describe_exit(code: Option<i32>, signal: Option<i32>) -> String {
    match (code, signal) {
        (_, Some(sig)) => format!("The engine process was killed by signal {sig}."),
        // Not an error to the OS, but it is one to us: nothing asked it to leave.
        (Some(0), None) => "The engine process exited on its own (status 0).".to_string(),
        (Some(c), None) => format!("The engine process exited with status {c}."),
        (None, None) => "The engine process ended unexpectedly.".to_string(),
    }
}

/// How a stop attempt ended. Recorded in the log the failure panel shows, so "the engine did not
/// go away politely" is visible rather than inferred.
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum StopOutcome {
    /// It had already exited before we signalled anything — so we signalled nothing. This is also
    /// the guard against signalling a RECYCLED pid: see `stop_process`.
    AlreadyGone,
    /// SIGTERM was enough. The engine ran its own teardown and released the Kùzu writer lock.
    Graceful,
    /// SIGTERM was not enough (or could not be sent), so it was SIGKILLed.
    Escalated { reason: String },
}

impl StopOutcome {
    pub(crate) fn describe(&self) -> String {
        match self {
            StopOutcome::AlreadyGone => "it had already exited".to_string(),
            StopOutcome::Graceful => "it exited after SIGTERM".to_string(),
            StopOutcome::Escalated { reason } => format!("SIGKILL was needed — {reason}"),
        }
    }
}

/// Ask the OS to send SIGTERM to `pid`.
///
/// WHY A SUBPROCESS AND NOT `libc::kill`: this crate has no `libc` dependency and adding one is
/// outside the change that needed the signal. `kill(1)` is a two-millisecond fork/exec around the
/// exact syscall, and it runs at most twice in the lifetime of the app (quit, restart). If a
/// `libc`/`nix` dependency ever lands here for another reason, replace this body with
/// `libc::kill(pid as i32, libc::SIGTERM)` — the ladder around it does not change.
///
/// The spellings are tried in order because `kill(1)` lives in different places across systems
/// (`/bin/kill` on macOS and Debian, `/usr/bin/kill` elsewhere) and PATH lookup is the last
/// resort rather than the first, so a hostile PATH entry cannot be what we run.
#[cfg(unix)]
pub(crate) fn send_terminate(pid: u32) -> Result<(), String> {
    use std::process::Stdio;

    let mut last = format!("no usable kill(1) found to signal pid {pid}");
    for program in ["/bin/kill", "/usr/bin/kill", "kill"] {
        match std::process::Command::new(program)
            .args(["-TERM", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
        {
            Ok(status) if status.success() => return Ok(()),
            // The program exists and refused: no such process, or not ours. Reporting THAT is
            // more useful than trying the next spelling, which would refuse identically.
            Ok(status) => return Err(format!("`{program} -TERM {pid}` failed ({status})")),
            // This spelling is not on this machine — try the next one.
            Err(e) => last = format!("{program}: {e}"),
        }
    }
    Err(last)
}

/// Windows has no SIGTERM, and the usual substitutes do not reach this child: `taskkill` without
/// `/F` posts `WM_CLOSE`, which a windowless Python process never receives, and
/// `GenerateConsoleCtrlEvent` needs a shared console that `CREATE_NO_WINDOW` (which
/// tauri-plugin-shell always sets) means we do not have. Rather than burn the grace period on a
/// signal that cannot land, we say so and let the ladder escalate immediately — which is exactly
/// the behaviour Windows had before this change.
#[cfg(not(unix))]
pub(crate) fn send_terminate(_pid: u32) -> Result<(), String> {
    Err("this platform has no SIGTERM reachable from here".to_string())
}

/// SIGTERM → wait → SIGKILL, over an arbitrary child.
///
/// THE BUG THIS FIXES: `CommandChild::kill()` is SIGKILL, and under PyInstaller's `--onefile`
/// bootloader the process Tauri spawned is the BOOTLOADER, not the interpreter. SIGKILL cannot be
/// caught, so it kills the bootloader and the real engine — the process actually holding
/// `graph.kuzu`'s single-writer lock — survives until its own `CG_PARENT_PID` watchdog next polls,
/// up to 2 seconds later. Quit and relaunch inside that window and the new engine cannot open the
/// memory. SIGTERM does not have that problem: the bootloader installs a forwarding handler,
/// passes the signal to the interpreter, waits for it, and only then cleans up and exits. So
/// after a GRACEFUL stop the child's exit genuinely means the engine is gone; after an ESCALATED
/// one it does not, which is why only that path pauses afterwards.
///
/// MEASURED 2026-08-19 against the real frozen --onefile binary, because until then this whole
/// paragraph was reasoned from PyInstaller's documented behaviour and never observed. Sending
/// SIGTERM to the bootloader and watching both pids:
///
///     interpreter (the process holding graph.kuzu):  gone in 0.27s
///     bootloader  (the process Tauri spawned):        STILL ALIVE
///
/// Two things follow, and the second was not predicted. The forwarding does work, and 0.27s sits
/// comfortably inside the 1.5s grace — so the lock is released well before the escalation, which
/// is the property that mattered. But the BOOTLOADER OUTLIVES ITS OWN CHILD, so the SIGKILL below
/// is not belt-and-braces: it is what actually reaps the process Tauri is holding a handle to.
/// Removing the escalation because "SIGTERM works" would leak a bootloader per restart.
///
/// WHY WE CHECK `has_exited` FIRST, before signalling: the shell plugin reaps the child on a
/// background thread, so a child that died on its own may already be a free pid that the OS can
/// hand to an unrelated process. Signalling a raw pid we no longer own would be aimed at a
/// stranger. `CommandChild::kill()` has no such problem (shared_child holds the state lock and
/// no-ops once waited), which is why the escalation may use it freely and the SIGTERM may not.
pub(crate) fn stop_process(
    pid: u32,
    grace: Duration,
    poll: Duration,
    mut has_exited: impl FnMut() -> bool,
    hard_kill: impl FnOnce(),
) -> StopOutcome {
    if has_exited() {
        return StopOutcome::AlreadyGone;
    }

    let reason = match send_terminate(pid) {
        Ok(()) => {
            let deadline = Instant::now() + grace;
            loop {
                if has_exited() {
                    return StopOutcome::Graceful;
                }
                if Instant::now() >= deadline {
                    break;
                }
                std::thread::sleep(poll);
            }
            format!("it was still alive {grace:?} after SIGTERM")
        }
        Err(e) => format!("SIGTERM could not be sent ({e})"),
    };

    hard_kill();
    StopOutcome::Escalated { reason }
}

/// A loopback port, still held.
///
/// The listener is the RESERVATION: as long as this value is alive, nothing else on the machine
/// can bind that port. `free_port` used to drop the listener before returning, which opened the
/// TOCTOU window at the earliest possible moment — before token generation, before the sidecar
/// binary was even located. Handing the live listener back lets the caller keep the port for all
/// of its own setup and release it at the last instant. See `start_sidecar` for the release, and
/// for an honest account of the window that remains.
pub(crate) struct PortReservation {
    pub(crate) port: u16,
    // Held for its Drop, which is what releases the port. Never read.
    pub(crate) _listener: TcpListener,
}

/// Ask the OS for a free loopback port, and KEEP it until the caller drops the reservation.
///
/// Failure is returned, never panicked: both of the `.expect()`s that used to be here aborted the
/// process before any window existed, which on Windows (`windows_subsystem = "windows"`) meant no
/// console, no message, and nothing to report. Every caller funnels this string into the engine
/// log and the "engine stopped" panel instead.
pub(crate) fn reserve_port() -> Result<PortReservation, String> {
    let listener = TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("could not find a free loopback port: {e}"))?;
    let addr = listener
        .local_addr()
        .map_err(|e| format!("bound listener has no local address: {e}"))?;
    Ok(PortReservation { port: addr.port(), _listener: listener })
}

pub(crate) fn generate_token() -> String {
    // 32 bytes of randomness, hex-encoded. This is a bearer credential for a process that can
    // read and write the user's whole memory graph, so it must not be guessable.
    let mut bytes = [0u8; 32];
    rand::thread_rng().fill(&mut bytes);
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

/// Start a sidecar and take ownership of it.
///
/// The caller MUST have killed any previous child first (see `cg_restart_engine`) — this
/// overwrites the stored handle, and a handle we overwrite is a process we can never kill.
///
/// Every failure here is returned, never `?`-propagated out of `setup`: a missing binary or a
/// corrupt bundle must produce a window that SAYS the engine could not start, not an app that
/// aborts before it draws anything.
pub(crate) fn start_sidecar(app: &tauri::AppHandle) -> Result<(), String> {
    let reservation = reserve_port()?;
    let port = reservation.port;
    let token = generate_token();

    // ── ONEDIR, NOT ONEFILE (D20) ────────────────────────────────────────────────────────────
    //
    // This used to be `app.shell().sidecar("cg-sidecar")`, which resolves Tauri's `externalBin` —
    // and `externalBin` resolves to exactly ONE file, so the engine had to be a `--onefile`
    // PyInstaller build. A onefile binary SELF-EXTRACTS TO A TEMP DIRECTORY ON EVERY LAUNCH. That
    // was tolerable at 121 MB and becomes indefensible once the extraction model is bundled: the
    // app would write well over a gigabyte to /tmp every time it opened, and the resulting slow
    // start would be blamed on the model rather than on packaging.
    //
    // So the engine ships as a DIRECTORY resource and we spawn the inner binary by resolved path.
    // Nothing extracts; the app starts by exec'ing a file that is already on disk. This is also
    // what makes NOTARISATION possible at all — codesign cannot reach the dylibs inside a onefile
    // archive — which the website download will need.
    //
    // ⚠️ NO NEW PERMISSION IS REQUIRED, and that is worth stating because it looks like it should
    // be. `capabilities/main.toml` documents that the shell plugin's RUST api performs no ACL or
    // scope check — that check lives only in the JS-facing `plugin:shell|execute` command, which
    // this app never calls. `.command(path)` is exactly as reachable from Rust as `.sidecar()`
    // was, and the webview gains nothing: `shell:allow-execute` remains ungranted.
    let engine_path = app
        .path()
        .resolve("engine/cg-sidecar", tauri::path::BaseDirectory::Resource)
        .map_err(|e| format!("Could not locate the bundled engine directory: {e}"))?;
    if !engine_path.exists() {
        // A specific, actionable failure rather than a generic spawn error. This is the shape a
        // broken bundle takes, and the engine-down panel shows this string verbatim.
        return Err(format!(
            "The bundled engine is missing from this app (expected it at {}). \
             The download may be incomplete or damaged.",
            engine_path.display()
        ));
    }

    let command = app
        .shell()
        .command(&engine_path)
        // The token goes in the child's ENVIRONMENT, never on the argv: argv is readable by any
        // other local user via `ps` / /proc/<pid>/cmdline, a child's environment is not.
        .env("CG_AUTH_TOKEN", token.clone())
        // Our own pid, so the sidecar can notice if we die WITHOUT closing the window — a crash
        // or a force-quit skips the cleanup below entirely.
        //
        // Under --onefile this was strictly NECESSARY: the bootloader sat between us and the real
        // interpreter, so the engine's own getppid() was the bootloader rather than us. Onedir
        // removes that middle process (measured: 1 engine process now, not 2), so getppid() would
        // in fact be correct today. Passing it explicitly ANYWAY, because a watchdog that infers
        // its parent is one packaging change away from watching the wrong process — which is
        // exactly the bug this variable was introduced to fix.
        .env("CG_PARENT_PID", std::process::id().to_string())
        // The bundled extraction model, ON in the desktop app (D14). It is OFF by default in the
        // engine because a library import should not silently load 830 MB of weights and start
        // proposing — but the app is exactly the context that promise was written for: a user who
        // drops a document here expects a graph, not searchable text and an empty Graph tab.
        //
        // It still only ever PROPOSES. Everything it finds goes through the same review queue,
        // and its auto-accept threshold is unreachable by default (D15), so nothing reaches the
        // graph without a person.
        .env("CG_SPOTTER", "on")
        .args(["--port", &port.to_string()]);
    // Where the MCP launcher is, so `/v1/clients/connect` writes it into client configs (see
    // launcher.rs). Absent when not running from a bundle; the engine then checks the default path.
    let command = match crate::launcher::installed() {
        Some(p) => command.env("CG_MCP_LAUNCHER", p.as_os_str()),
        None => command,
    };
    // cg48 fix round (M11): where promised drops are staged, so a redaction of a document also
    // scrubs a staged plaintext copy of it (matched by content hash; see canongraph/import_staging.py).
    let command = match crate::files::staging_root(app) {
        Ok(p) => command.env("CG_IMPORT_STAGING", p.as_os_str()),
        Err(_) => command,
    };

    // THE TOCTOU WINDOW OPENS HERE, and not one statement earlier. Everything above — generating
    // the bearer token, locating the sidecar binary, building the argv and environment — now
    // happens while we still hold the port, so none of it is inside the race.
    //
    // WHAT REMAINS, stated plainly: from this drop until the sidecar's own `bind()` succeeds, the
    // port is unowned. That gap is dominated by the child's startup (process spawn, PyInstaller
    // extraction, interpreter boot — seconds, not microseconds), and NOTHING in this file can
    // shrink it, because the child cannot bind a port we are still holding. A local process that
    // wins that race would be handed the bearer token by the first `cg_call`, because `cg_call`
    // proceeds while the status is `Starting` and has no way to tell our sidecar from a squatter.
    // The real close is a handshake — pass the listening socket to the child, or have the child
    // report its own port back — and that needs a change on the Python side, which is not in this
    // file. This is a NARROWED race, not a closed one; do not read it as closed.
    drop(reservation);

    let (rx, child) = command
        .spawn()
        .map_err(|e| format!("Could not start the engine process: {e}"))?;

    let engine = app.state::<Engine>();
    *lock(&engine.child) = Some(child);
    // Bump the generation BEFORE anything else can report on this child, so a previous
    // generation's pump is already muted by the time it notices its own child died.
    let generation = lock(&engine.state).note_started(port, token);
    {
        let mut log = lock(&engine.log);
        log.clear();
        log.push_line(format!("— starting the engine on 127.0.0.1:{port} —"));
    }

    tauri::async_runtime::spawn(pump_sidecar(app.clone(), rx, generation));
    Ok(())
}

/// Drain the child's event stream for as long as it lives.
///
/// This receiver is the whole diagnostic channel, and it used to be bound to `_rx` and dropped.
/// Two things went with it: the engine's own output, and the `Terminated` event that is the only
/// notification we ever get that the engine died. (Dropping it is not even free — the plugin's
/// channel has capacity 1, so nothing was being read and the pipe readers simply gave up.)
pub(crate) async fn pump_sidecar(
    app: tauri::AppHandle,
    mut rx: tauri::async_runtime::Receiver<CommandEvent>,
    generation: u64,
) {
    while let Some(event) = rx.recv().await {
        let Some(engine) = app.try_state::<Engine>() else { return };

        // A superseded child is still allowed to be noisy on its way out; none of it describes
        // the engine the user is now looking at, so none of it reaches the panel.
        if lock(&engine.state).generation != generation {
            continue;
        }

        let exit_detail = match event {
            CommandEvent::Stdout(bytes) | CommandEvent::Stderr(bytes) => {
                lock(&engine.log).push_chunk(&bytes);
                None
            }
            CommandEvent::Error(err) => Some(format!("Lost contact with the engine process: {err}")),
            CommandEvent::Terminated(TerminatedPayload { code, signal }) => {
                Some(describe_exit(code, signal))
            }
            // `CommandEvent` is #[non_exhaustive]; an unknown variant is not a death.
            _ => None,
        };

        if let Some(detail) = exit_detail {
            lock(&engine.log).push_line(detail.clone());
            let changed = lock(&engine.state).note_exit(generation, detail);
            if changed {
                emit_status(&app);
            }
        }
    }
}

/// Stop the child we own, politely first. Blocking: call it off the UI thread where you can.
///
/// `has_exited` reads our OWN status rather than probing the pid, and that choice is doing two
/// jobs. It is free (no syscall per poll), and it is the recycled-pid guard `stop_process`
/// depends on: the status flips to `Stopped` when the output pump sees `Terminated`, which is
/// the same moment the shell plugin's waiter reaps the child, so "already gone" is exactly
/// "this pid may no longer be ours".
///
/// If the pump is somehow not delivering, this degrades to waiting out the grace period and then
/// doing precisely what the code did before: `child.kill()`. Slower to quit, never worse.
pub(crate) fn stop_owned_child(app: &tauri::AppHandle, child: CommandChild) -> StopOutcome {
    let pid = child.pid();
    let handle = app.clone();
    let outcome = stop_process(
        pid,
        ENGINE_STOP_GRACE,
        ENGINE_STOP_POLL,
        || match handle.try_state::<Engine>() {
            Some(engine) => matches!(lock(&engine.state).status, EngineStatus::Stopped { .. }),
            // No managed state means the app is tearing down; nothing will ever report an exit,
            // so waiting for one would just burn the whole grace period.
            None => true,
        },
        move || {
            let _ = child.kill();
        },
    );

    if let Some(engine) = app.try_state::<Engine>() {
        lock(&engine.log)
            .push_line(format!("— stopping the engine (pid {pid}): {} —", outcome.describe()));
    }

    // A SIGKILL took out the PyInstaller bootloader, which does NOT propagate it to the
    // interpreter, so the engine may still hold the Kùzu writer lock for up to the watchdog's
    // 2-second poll. Pausing here does not fully cover that, and it is not meant to.
    //
    // WHAT ACTUALLY COVERS IT TODAY — undocumented until now, and load-bearing on both halves:
    //   1. `canongraph/server.py` caches `_BACKEND` only on SUCCESS, so a failed open is retried
    //      on the next request instead of being memoised into a permanently broken engine.
    //   2. the app's boot probe (`loadRail` → `probe(20, 500)` in
    //      desktop/app/src/lib/stores/memory.svelte.ts) retries 20 times at 500ms, a 10-second window that
    //      comfortably outlasts a ≤2s lock overhang.
    // Neither was written as a defence against this; both accidentally are one. They are the
    // reason quit-then-relaunch appears fine today, and this comment exists so that whoever
    // shortens that retry loop or memoises a failed backend knows what they are removing. Keep
    // the belt AND the braces.
    if matches!(outcome, StopOutcome::Escalated { .. }) {
        std::thread::sleep(ENGINE_STOP_SETTLE);
    }
    outcome
}

/// The engine's current state and its recent output, on demand.
///
/// The UI calls this on boot because the events it would otherwise rely on can predate the
/// webview: a sidecar that fails to spawn is already dead before any listener exists.
#[tauri::command]
pub(crate) fn cg_engine_status(state: tauri::State<'_, Engine>) -> EngineStatusPayload {
    status_payload(&state)
}

/// Kill the engine we own and start a fresh one — new port, new token.
///
/// The ownership rule from `Sidecar`'s doc comment is the tricky part of a restart: we must kill
/// exactly the child we spawned, and we must not end up owning two. `take()` before `kill()`
/// means the handle is gone from the state whether the kill succeeds or not, and the
/// `restarting` flag means a double-click cannot start a second engine behind the first.
#[tauri::command]
pub(crate) async fn cg_restart_engine(app: tauri::AppHandle) -> Result<EngineStatusPayload, String> {
    {
        let engine = app.state::<Engine>();
        if engine
            .restarting
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return Err("A restart is already in progress.".to_string());
        }
    }

    // 1. Stop the child we own, if we still have one. Only ours, never a server we merely found.
    //    The handle leaves the state before we block on it, so nothing else can reach for a
    //    process that is on its way out.
    let taken = {
        let engine = app.state::<Engine>();
        let taken = lock(&engine.child).take();
        taken
    };

    // 2. A kill is asynchronous: the process is signalled, not gone. The engine holds a Kùzu
    //    single-writer lock on the user's memory, and a new one that starts before the old one
    //    has actually exited fails to acquire it — which would turn "Restart engine" into a
    //    button that reliably reports the memory is in use by a ghost of itself. `stop_owned_child`
    //    waits for the actual exit rather than sleeping a fixed guess, so the common case is both
    //    faster AND correct. It blocks, so it runs on a worker thread and the UI stays responsive.
    if let Some(child) = taken {
        let handle = app.clone();
        let _ = tauri::async_runtime::spawn_blocking(move || stop_owned_child(&handle, child)).await;
    }

    // 3. Fresh engine.
    let outcome = start_sidecar(&app);
    {
        let engine = app.state::<Engine>();
        if let Err(ref detail) = outcome {
            lock(&engine.log).push_line(detail.clone());
            lock(&engine.state).note_failed_to_start(detail.clone());
        }
        engine.restarting.store(false, Ordering::SeqCst);
    }
    emit_status(&app);

    let payload = status_payload(&app.state::<Engine>());
    match outcome {
        Ok(()) => Ok(payload),
        Err(detail) => Err(detail),
    }
}

/// The crash-and-recover machinery, tested where it is pure.
///
/// Everything that decides WHAT the user is told — how much output is kept, whether a report is
/// still relevant, what an exit code means — lives in `LogBuffer`, `EngineState` and
/// `describe_exit` precisely so it can be tested without spawning anything. The parts that cannot
/// be (spawning, killing, emitting) were verified by hand against a running app: kill the sidecar
/// from outside, watch the window enter the stopped state, press Restart.
#[cfg(test)]
mod engine {
    use super::{describe_exit, EngineState, EngineStatus, LogBuffer, LOG_CAPACITY};

    #[test]
    fn the_log_buffer_keeps_the_most_recent_lines_and_no_more() {
        let mut log = LogBuffer::new();
        for i in 0..(LOG_CAPACITY + 50) {
            log.push_line(format!("line {i}"));
        }
        // Bounded: a desktop session runs for days and the engine logs every request.
        assert_eq!(log.lines.len(), LOG_CAPACITY);
        // And it is the TAIL that survives — a crash message is the last thing printed, so a
        // buffer that dropped the newest lines would discard the only line that matters.
        assert_eq!(log.lines.back().unwrap(), &format!("line {}", LOG_CAPACITY + 49));
        assert_eq!(log.lines.front().unwrap(), "line 50");
        assert_eq!(log.dropped, 50);
    }

    #[test]
    fn the_snapshot_admits_when_it_is_not_the_whole_story() {
        let mut log = LogBuffer::new();
        for i in 0..(LOG_CAPACITY + 1) {
            log.push_line(format!("line {i}"));
        }
        let snapshot = log.snapshot();
        assert_eq!(snapshot.len(), LOG_CAPACITY + 1, "one banner line plus the buffer");
        assert!(
            snapshot[0].contains("1 earlier line(s) not shown"),
            "a truncated log must say so, not imply line 1 was the beginning: {:?}",
            snapshot[0]
        );
        assert_eq!(snapshot[1], "line 1");
    }

    #[test]
    fn a_short_log_has_no_banner() {
        let mut log = LogBuffer::new();
        log.push_line("only line");
        assert_eq!(log.snapshot(), vec!["only line".to_string()]);
    }

    #[test]
    fn a_raw_chunk_is_split_into_lines_and_blank_ones_are_dropped() {
        let mut log = LogBuffer::new();
        // \r\n, a trailing newline, and a blank line — all three appear in real engine output,
        // and each would otherwise show up in the panel as visible junk.
        log.push_chunk(b"first\r\nsecond\n\nthird\n");
        assert_eq!(log.snapshot(), vec!["first", "second", "third"]);
    }

    #[test]
    fn invalid_utf8_costs_a_character_not_the_traceback() {
        let mut log = LogBuffer::new();
        log.push_chunk(&[b'o', b'k', 0xff, b'!', b'\n']);
        let snapshot = log.snapshot();
        assert_eq!(snapshot.len(), 1);
        assert!(snapshot[0].starts_with("ok"), "{:?}", snapshot[0]);
        assert!(snapshot[0].ends_with('!'), "{:?}", snapshot[0]);
    }

    #[test]
    fn clearing_resets_the_dropped_counter_too() {
        // A restart clears the log; leaving `dropped` set would make the fresh engine's first
        // screenful claim that earlier lines were hidden when nothing was.
        let mut log = LogBuffer::new();
        for i in 0..(LOG_CAPACITY + 5) {
            log.push_line(format!("line {i}"));
        }
        log.clear();
        log.push_line("fresh start");
        assert_eq!(log.snapshot(), vec!["fresh start".to_string()]);
    }

    #[test]
    fn a_new_state_is_stopped_because_nothing_has_been_started() {
        // The window can render before the sidecar exists; "starting" would be a lie and
        // "running" would be worse.
        let state = EngineState::new();
        assert_eq!(state.status.name(), "stopped");
        assert_eq!(state.generation, 0);
    }

    #[test]
    fn starting_then_answering_is_what_makes_the_engine_running() {
        let mut state = EngineState::new();
        let generation = state.note_started(51000, "tok".to_string());
        assert_eq!(generation, 1);
        assert_eq!(state.status, EngineStatus::Starting);
        assert_eq!(state.port, 51000);
        assert_eq!(state.token, "tok");

        state.note_reachable();
        assert_eq!(state.status, EngineStatus::Running);
    }

    #[test]
    fn a_late_reply_cannot_resurrect_a_stopped_engine() {
        // A request in flight when the process dies can land after the crash report. If that
        // promoted the state back to running, the UI would flicker out of the stopped panel and
        // the user would be back to an app that silently does nothing.
        let mut state = EngineState::new();
        let generation = state.note_started(51000, "tok".to_string());
        assert!(state.note_exit(generation, "boom".to_string()));
        state.note_reachable();
        assert_eq!(state.status, EngineStatus::Stopped { detail: "boom".to_string() });
    }

    #[test]
    fn an_exit_report_stops_the_engine_and_carries_its_reason() {
        let mut state = EngineState::new();
        let generation = state.note_started(51000, "tok".to_string());
        state.note_reachable();
        assert!(state.note_exit(generation, "killed by signal 9".to_string()));
        assert_eq!(state.status.name(), "stopped");
        assert_eq!(state.status.detail(), "killed by signal 9");
    }

    #[test]
    fn a_superseded_childs_death_is_ignored_after_a_restart() {
        // THE restart bug this generation counter exists to prevent: `cg_restart_engine` kills
        // the old child and spawns a new one, and the old child's Terminated event arrives a
        // moment later. Without the generation check it would stop the engine that just started.
        let mut state = EngineState::new();
        let old = state.note_started(51000, "old".to_string());
        let new = state.note_started(51001, "new".to_string());
        assert_ne!(old, new);

        assert!(
            !state.note_exit(old, "the old child died".to_string()),
            "a superseded generation's exit must be ignored"
        );
        assert_eq!(state.status, EngineStatus::Starting);
        assert_eq!(state.port, 51001);

        // The CURRENT child's death still lands.
        assert!(state.note_exit(new, "the new child died".to_string()));
        assert_eq!(state.status.detail(), "the new child died");
    }

    #[test]
    fn a_failed_spawn_is_a_stopped_engine_nothing_stale_can_revive() {
        let mut state = EngineState::new();
        let generation = state.note_started(51000, "tok".to_string());
        state.note_failed_to_start("Could not locate the bundled engine binary".to_string());
        assert_eq!(state.status.name(), "stopped");
        assert!(
            !state.note_exit(generation, "late news".to_string()),
            "the generation must move past the failed attempt"
        );
        assert_eq!(state.status.detail(), "Could not locate the bundled engine binary");
    }

    #[test]
    fn every_status_has_a_sentence_for_the_panel() {
        // The UI renders `detail` verbatim, so no state may hand it an empty string.
        for status in [
            EngineStatus::Starting,
            EngineStatus::Running,
            EngineStatus::Stopped { detail: "gone".to_string() },
        ] {
            assert!(!status.detail().is_empty(), "{:?} has no detail text", status);
            assert!(!status.name().is_empty());
        }
    }

    #[test]
    fn an_exit_is_described_in_words_the_user_can_act_on() {
        // A `kill -9` from outside — the exact scenario this feature was tested against.
        assert_eq!(
            describe_exit(None, Some(9)),
            "The engine process was killed by signal 9."
        );
        // A clean status 0 is still a failure here: nothing asked the engine to leave.
        assert!(describe_exit(Some(0), None).contains("on its own"));
        assert_eq!(describe_exit(Some(2), None), "The engine process exited with status 2.");
        assert!(!describe_exit(None, None).is_empty());
    }
}

/// Stopping the engine so that it is actually stopped.
///
/// These drive REAL child processes, because the whole finding is that a signal aimed at the
/// wrong process looks identical to a signal that worked: `child.kill()` returned `Ok` all along.
/// A mock would have reproduced that lie exactly.
#[cfg(test)]
mod stopping {
    use super::StopOutcome;
    use std::time::Duration;

    #[test]
    fn every_outcome_has_a_distinct_sentence_for_the_log() {
        // The failure panel prints these verbatim; an empty or duplicated one tells the user
        // nothing about which of the three things happened.
        let sentences = [
            StopOutcome::AlreadyGone.describe(),
            StopOutcome::Graceful.describe(),
            StopOutcome::Escalated { reason: "it ignored SIGTERM".to_string() }.describe(),
        ];
        assert_eq!(sentences[0], "it had already exited");
        assert_eq!(sentences[1], "it exited after SIGTERM");
        assert_eq!(sentences[2], "SIGKILL was needed — it ignored SIGTERM");
    }

    #[cfg(unix)]
    mod unix {
        use super::super::{send_terminate, stop_process, StopOutcome};
        use std::os::unix::process::ExitStatusExt;
        use std::process::{Child, Command, Stdio};
        use std::time::{Duration, Instant};

        /// A child that dies on SIGTERM, like the engine does.
        fn spawn_ordinary() -> Child {
            Command::new("/bin/sh")
                .args(["-c", "while :; do sleep 0.2; done"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .expect("could not spawn a test child")
        }

        /// A child that IGNORES SIGTERM — the escalation case, and the stand-in for a wedged
        /// engine that will not go politely.
        ///
        /// It announces itself on stdout AFTER installing the trap, and we block until that
        /// line arrives. Without the handshake the test is a race it usually loses: `spawn`
        /// returns as soon as the fork succeeds, so a SIGTERM sent immediately can land while
        /// the shell is still exec'ing — before `trap` has run — and the "stubborn" child dies
        /// of the default disposition, reporting a graceful stop that proves nothing.
        fn spawn_stubborn() -> Child {
            use std::io::{BufRead, BufReader};
            let mut child = Command::new("/bin/sh")
                .args(["-c", "trap '' TERM; echo ready; while :; do sleep 0.2; done"])
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn()
                .expect("could not spawn a test child");
            let stdout = child.stdout.take().expect("piped stdout");
            let mut line = String::new();
            BufReader::new(stdout).read_line(&mut line).expect("could not read readiness line");
            assert_eq!(line.trim(), "ready", "the stubborn child never installed its trap");
            child
        }

        /// Wait up to `limit` for the child to exit, returning the signal that killed it.
        /// Returns None if it is still running — which is a test FAILURE, not a timeout to
        /// swallow, so callers assert on it.
        fn reap_within(child: &mut Child, limit: Duration) -> Option<i32> {
            let deadline = Instant::now() + limit;
            while Instant::now() < deadline {
                if let Some(status) = child.try_wait().expect("try_wait failed") {
                    return Some(status.signal().unwrap_or(-1));
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            None
        }

        #[test]
        fn sigterm_actually_reaches_a_real_process() {
            // The primitive, proven rather than assumed. `CommandChild::kill()` is SIGKILL and
            // there is no SIGTERM anywhere in tauri-plugin-shell's API, so this is hand-rolled
            // and therefore has to be exercised.
            //
            // DELIBERATE BREAK (confirmed failing, then restored): change the argument in
            // `send_terminate` from "-TERM" to "-CONT". SIGCONT does not kill anything, the
            // child is still running when the window closes, and `reap_within` returns None.
            let mut child = spawn_ordinary();
            send_terminate(child.id()).expect("SIGTERM could not be sent");
            let signal = reap_within(&mut child, Duration::from_secs(3));
            assert_eq!(
                signal,
                Some(15),
                "the child was not terminated by SIGTERM (15); still running or killed some \
                 other way"
            );
        }

        #[test]
        fn a_cooperative_child_is_never_sigkilled() {
            // The whole point of the ladder: the polite signal is enough, and the hard kill —
            // which is what leaves the PyInstaller interpreter alive holding the Kùzu lock — is
            // never reached.
            //
            // DELIBERATE BREAK (confirmed failing, then restored): in `stop_process`, call
            // `hard_kill()` unconditionally before returning `Graceful`. `killed` flips to true
            // and the second assertion fails.
            let mut child = spawn_ordinary();
            let pid = child.id();
            let killed = std::cell::Cell::new(false);

            let outcome = {
                let child = std::cell::RefCell::new(&mut child);
                stop_process(
                    pid,
                    Duration::from_secs(3),
                    Duration::from_millis(10),
                    || child.borrow_mut().try_wait().expect("try_wait failed").is_some(),
                    || killed.set(true),
                )
            };

            assert_eq!(outcome, StopOutcome::Graceful);
            assert!(!killed.get(), "SIGKILL was used on a child that had already gone politely");
            assert_eq!(
                child.wait().expect("wait failed").signal(),
                Some(15),
                "the child should have died of SIGTERM"
            );
        }

        #[test]
        fn a_stubborn_child_is_escalated_to_sigkill_after_the_grace_period() {
            // DELIBERATE BREAK (confirmed failing, then restored): delete the `hard_kill();`
            // call at the end of `stop_process`. The stubborn child survives, `reap_within`
            // returns None, and the app is back to leaking an engine on every quit.
            let mut child = spawn_stubborn();
            let pid = child.id();
            // A short grace so the test is fast; the ladder's shape is what is under test, not
            // ENGINE_STOP_GRACE's particular value (that is pinned separately).
            let grace = Duration::from_millis(300);
            let started = Instant::now();

            let outcome = {
                let cell = std::cell::RefCell::new(&mut child);
                stop_process(
                    pid,
                    grace,
                    Duration::from_millis(10),
                    || cell.borrow_mut().try_wait().expect("try_wait failed").is_some(),
                    || cell.borrow_mut().kill().expect("SIGKILL failed"),
                )
            };

            match &outcome {
                StopOutcome::Escalated { reason } => assert!(
                    reason.contains("still alive"),
                    "the log line must say WHY we had to escalate, got {reason:?}"
                ),
                other => panic!("expected an escalation, got {other:?}"),
            }
            assert!(
                started.elapsed() >= grace,
                "escalated after {:?}, before the grace period was up — a child that was merely \
                 slow to exit would be SIGKILLed for no reason",
                started.elapsed()
            );
            assert_eq!(
                reap_within(&mut child, Duration::from_secs(3)),
                Some(9),
                "the stubborn child was not SIGKILLed"
            );
        }

        #[test]
        fn a_child_believed_dead_is_not_signalled_at_all() {
            // The recycled-pid guard. Once the shell plugin's waiter thread has reaped the
            // child, the pid can belong to some unrelated process, and a raw `kill` aimed at it
            // would hit a stranger. `stop_process` must therefore signal NOTHING when it is
            // already told the child is gone.
            //
            // DELIBERATE BREAK (confirmed failing, then restored): remove the leading
            // `if has_exited() { return AlreadyGone; }` from `stop_process`. The still-running
            // child then receives the SIGTERM aimed at a pid we claimed was dead, and the
            // "still alive" assertion fails.
            let mut child = spawn_ordinary();
            let pid = child.id();
            let killed = std::cell::Cell::new(false);

            let outcome = stop_process(
                pid,
                Duration::from_secs(3),
                Duration::from_millis(10),
                || true, // "it is already gone" — the lie a recycled pid tells
                || killed.set(true),
            );

            // The substantive check FIRST, so the mutation above is caught by the thing that
            // actually matters (a stranger's process receiving a signal) rather than by a
            // bookkeeping assertion that happens to fire earlier.
            std::thread::sleep(Duration::from_millis(200));
            assert_eq!(
                child.try_wait().expect("try_wait failed").map(|s| s.signal()),
                None,
                "the process at that pid was signalled — that pid could have been anyone's"
            );
            assert_eq!(outcome, StopOutcome::AlreadyGone);
            assert!(!killed.get(), "a child we believed already dead was SIGKILLed anyway");

            let _ = child.kill();
            let _ = child.wait();
        }
    }

    #[test]
    fn the_grace_period_beats_the_engines_own_watchdog() {
        // desktop/sidecar.py's CG_PARENT_PID watchdog polls every 2s. If our ladder were slower
        // than that, the watchdog would always be what stopped the engine and this ladder would
        // never be the mechanism — the finding would look fixed while the 2-second lock overhang
        // stayed exactly where it was.
        assert!(
            super::ENGINE_STOP_GRACE < Duration::from_secs(2),
            "ENGINE_STOP_GRACE must stay under the sidecar's 2s watchdog poll"
        );
        assert_eq!(super::ENGINE_STOP_GRACE, Duration::from_millis(1500));
        assert!(super::ENGINE_STOP_POLL < super::ENGINE_STOP_GRACE);
    }
}

/// The loopback port, and how long we hold it.
#[cfg(test)]
mod port {
    use super::reserve_port;
    use std::net::TcpListener;

    #[test]
    fn the_port_stays_reserved_until_the_reservation_is_dropped() {
        // M1 / Gate-2 F-12: the TOCTOU window is the time between "the OS said this port is
        // free" and "the sidecar bound it". `reserve_port` hands back a LIVE listener so the
        // caller can keep the port through token generation and command construction and release
        // it at the last instant, instead of releasing it immediately and doing that work inside
        // the race.
        //
        // DELIBERATE BREAK (confirmed failing, then restored): drop the listener inside
        // `reserve_port` (keep only `port` in the struct, `_listener: ()`). The mid-test bind
        // then SUCCEEDS, which is the old behaviour and the wider window.
        let reservation = reserve_port().expect("could not reserve a loopback port");
        let port = reservation.port;
        assert_ne!(port, 0, "the OS must have named an actual port");

        let squatter = TcpListener::bind(("127.0.0.1", port));
        assert!(
            squatter.is_err(),
            "port {port} was bindable by someone else while we were still holding the \
             reservation — the reservation reserves nothing"
        );

        drop(reservation);
    }

    #[test]
    fn dropping_the_reservation_releases_the_port() {
        // The sidecar must be able to bind the port once we let go of it.
        //
        // NOT tested on a `reserve_port()` port: that one is EPHEMERAL (bind to :0), and between
        // our drop and our re-bind any parallel test's `bind(":0")` or outgoing `connect()` (the
        // mock OIDC server, reqwest clients, the updater feed…) may be handed exactly that port by
        // the kernel — the flake this used to be. A port BELOW the ephemeral range
        // (macOS/BSD: 49152–65535; Linux: 32768–60999) is never auto-assigned, so only this test
        // can take it back. The reservation type and its drop are the code under test either way.
        let mut held = None;
        for port in (20_000u16..30_000).step_by(37) {
            if let Ok(l) = TcpListener::bind(("127.0.0.1", port)) {
                held = Some((port, l));
                break;
            }
        }
        let (port, listener) = held.expect("no free non-ephemeral loopback port to test with");
        let reservation = super::PortReservation { port, _listener: listener };
        assert!(TcpListener::bind(("127.0.0.1", port)).is_err(), "held, yet bindable");
        drop(reservation);
        TcpListener::bind(("127.0.0.1", port))
            .expect("the port was not released when the reservation was dropped");
    }

    #[test]
    fn reserving_reports_failure_instead_of_panicking() {
        // The M1 half that was already fixed by the engine-failure-panel work and must stay
        // fixed: this returns a Result, so a startup failure reaches the panel rather than
        // aborting the process before any window exists (on Windows, with no console, silently).
        // Typed as a Result at the call site — the compiler is the assertion.
        let reservation: Result<_, String> = reserve_port();
        assert!(reservation.is_ok(), "no loopback port available on this machine");
    }
}

/// The frozen-sidecar build recipe. Rust is an odd place to assert on a PyInstaller spec, but the
/// spec is one of the two files this change owns and these properties are cheap to lose.
#[cfg(test)]
mod packaging {
    fn spec() -> String {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .expect("src-tauri always has a parent")
            .join("cg-sidecar.spec");
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("cannot read {path:?}: {e}"))
    }

    /// Just the `EXE(...)` call, so a comment that merely MENTIONS the flag cannot satisfy — or
    /// break — an assertion about what the build actually does.
    fn exe_call(spec: &str) -> String {
        let start = spec.find("EXE(").expect("cg-sidecar.spec has no EXE(...) call");
        let end = spec[start..].find(')').expect("unterminated EXE(...) call") + start;
        spec[start..=end].to_string()
    }

    #[test]
    fn the_sidecar_is_built_windowless() {
        // M3. A console-subsystem build shows a console window next to the app window on
        // Windows. The sidecar is spawned by the shell and is never a program a user runs.
        //
        // DELIBERATE BREAK (confirmed failing, then restored): put `console=True` back in the
        // EXE(...) call in desktop/cg-sidecar.spec. Both assertions fail.
        let call = exe_call(&spec());
        assert!(
            call.contains("console=False"),
            "the EXE(...) call must build the sidecar windowless, got: {call}"
        );
        assert!(
            !call.contains("console=True"),
            "the EXE(...) call still asks for a console subsystem build, got: {call}"
        );
    }

    #[test]
    fn the_build_time_model_guard_survived_the_console_change() {
        // Standing rule 4 — do not widen a fix. The console flag lives in the same `EXE(...)`
        // call as nothing else, but it is in the same file as the guard that refuses to build a
        // bundle with no embedder in it (tests/test_sidecar_freeze.py pins the guard's shape;
        // this pins that the guard is still THERE, from the side that changed the file).
        let spec = spec();
        assert!(
            spec.contains("raise SystemExit("),
            "the build-time guard that refuses to ship a bundle without the embedder is gone"
        );
        assert!(
            spec.contains("if not os.path.isdir(_model):"),
            "the embedder-present check is gone"
        );
        assert!(
            // Bundled through hf_bundle.model_datas since fb2207d (each weight once, not twice).
            spec.contains("_hfb.model_datas(_model, \"hf/hub/models--minishlab--potion-base-8M\")"),
            "the embedder is no longer bundled into the frozen build"
        );
    }
}
