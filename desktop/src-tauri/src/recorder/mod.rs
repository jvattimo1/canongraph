//! Live call recording (calls2b): the microphone and the Mac's sound, written as two tracks of short
//! WAV chunks to a session folder the engine transcribes — while the call runs (near-live) and in
//! full after stop. No bot joins the meeting; nothing leaves the Mac from here.
//!
//!   machine.rs      the state machine and the call clock (pauses excluded)
//!   wav.rs          the chunk writer (crash-safe: a valid WAV at every flush)
//!   dsp.rs          mono, 16 kHz, level meter
//!   capture.rs      cpal streams + writer threads, one per track, kept on the call clock
//!   tap.rs          the global Core Audio process tap ("what the Mac plays")
//!   session.rs      the session folder: manifest, notes, crash recovery
//!   permissions.rs  Microphone / System Audio Recording, and the Settings panes
//!   calendar.rs     the opt-in "meeting starting — record?" offer (EventKit)
//!
//! The page drives it with `cg_rec_*` APP commands (not ACL-checked, like every command here; no
//! capability was added) and hears `rec://status` (levels, clock; 4×/s while recording),
//! `rec://stopped` (a recording closed — hand it to the engine), `rec://shortcut` and
//! `rec://meeting`. While recording, a menu-bar item shows the clock with Pause / Stop, and the
//! recording stops by itself when the call's app hangs up (micwatch::EndWatch; `rec://call-ended`
//! goes out just before that `rec://stopped`).

pub mod bar;
pub mod calendar;
pub mod capture;
pub mod dsp;
pub mod follow;
pub mod machine;
pub mod micwatch;
pub mod mute;
pub mod permissions;
pub mod session;
#[cfg(target_os = "macos")]
pub mod tap;
#[cfg(not(target_os = "macos"))]
#[path = "tap_other.rs"]
pub mod tap;
pub mod wav;

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Instant, SystemTime};

use rand::Rng;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager};

use crate::lock;
use capture::{Capture, Kind, Shared};
use machine::{Machine, Phase};
use session::{Manifest, Note, TrackInfo};

pub const CHUNK_SECS: u32 = 15;
pub const LAYOUTS: [&str; 5] = ["auto", "management", "expert", "customer", "internal"];
const TRAY_ID: &str = "cg-recording";
/// ⌃⌥⌘R — rare enough not to steal a key another app uses.
pub const SHORTCUT: &str = "Control+Alt+Super+KeyR";

struct Live {
    dir: PathBuf,
    manifest: Manifest,
    notes: Vec<Note>,
    capture: Option<Capture>,
    shared: Arc<Shared>,
    /// cg212: when this recording's microphone was muted in CanonGraph
    mute: mute::MuteLog,
}

pub struct Recorder {
    clock: Arc<Mutex<Machine>>,
    t0: Instant,
    live: Mutex<Option<Live>>,
    /// the session being closed by a stop (between taking it out of `live` and saving "stopped")
    stopping: Mutex<Option<String>>,
    calendar_on: AtomicBool,
    calendar_thread: AtomicBool,
    mic_on: AtomicBool,
    mic_thread: AtomicBool,
    /// the offer on screen, and when the last one was made (seconds since the epoch)
    offer: Mutex<Option<calendar::Meeting>>,
    last_offer: Mutex<i64>,
    offered: Mutex<HashSet<String>>,
    shortcut_on: AtomicBool,
    /// cg220: Settings › Calls wants ⌃⌥⌘M; it is REGISTERED only while a call records
    mute_shortcut_on: AtomicBool,
}

impl Recorder {
    pub fn new() -> Self {
        Recorder {
            clock: Arc::new(Mutex::new(Machine::default())),
            t0: Instant::now(),
            live: Mutex::new(None),
            stopping: Mutex::new(None),
            calendar_on: AtomicBool::new(false),
            calendar_thread: AtomicBool::new(false),
            mic_on: AtomicBool::new(false),
            mic_thread: AtomicBool::new(false),
            offer: Mutex::new(None),
            last_offer: Mutex::new(0),
            offered: Mutex::new(HashSet::new()),
            shortcut_on: AtomicBool::new(false),
            mute_shortcut_on: AtomicBool::new(false),
        }
    }
    fn now(&self) -> f64 {
        self.t0.elapsed().as_secs_f64()
    }
    fn phase(&self) -> Phase {
        lock(&self.clock).phase()
    }
    fn elapsed(&self) -> f64 {
        lock(&self.clock).elapsed(self.now())
    }
}

impl Default for Recorder {
    fn default() -> Self {
        Self::new()
    }
}

#[derive(Serialize, Clone)]
pub struct TrackStatus {
    pub running: bool,
    pub level: f32,
    pub heard: bool,
    pub device: Option<String>,
    pub error: Option<String>,
    /// the track runs but has heard only exact silence this many seconds while another app plays
    /// sound (an `error` means the track is not running; this means it hears nothing)
    pub silent_s: Option<u64>,
    /// cg212: "Mute my side": this (microphone) track is being written as silence
    pub muted: bool,
    pub seconds: f64,
    pub chunks: u64,
    pub dropped_blocks: u64,
}

#[derive(Serialize, Clone)]
pub struct Status {
    pub phase: Phase,
    pub session_id: Option<String>,
    pub title: Option<String>,
    pub memory: Option<String>,
    /// "Decide later": the call goes into no project and waits under Calls › To sort
    pub unsorted: bool,
    pub layout: Option<String>,
    pub consent_told: bool,
    pub elapsed_s: f64,
    pub mic: Option<TrackStatus>,
    pub system: Option<TrackStatus>,
    pub notes: usize,
    pub shortcut: Option<&'static str>,
    pub calendar: bool,
    /// the people the calendar event of this recording invited (not proof they are on the call)
    pub invited: Vec<String>,
}

fn track_status(sh: &Shared, k: Kind) -> TrackStatus {
    let t = sh.track(k);
    TrackStatus {
        running: t.running.load(Ordering::Relaxed),
        level: t.level(),
        heard: t.heard.load(Ordering::Relaxed),
        device: lock(&t.device).clone(),
        error: lock(&t.error).clone(),
        silent_s: t.silent_warning(),
        muted: k == Kind::Mic && t.muted.load(Ordering::Relaxed),
        seconds: (t.samples.load(Ordering::Relaxed) as f64 / 16_000.0 * 10.0).round() / 10.0,
        chunks: t.chunks_closed.load(Ordering::Relaxed),
        dropped_blocks: t.dropped_blocks.load(Ordering::Relaxed),
    }
}

fn status_of(r: &Recorder) -> Status {
    let live = lock(&r.live);
    let (sid, title, memory, unsorted, layout, consent, mic, system, notes) = match live.as_ref() {
        Some(l) => (
            Some(l.manifest.id.clone()),
            Some(l.manifest.title.clone()),
            l.manifest.memory.clone(),
            l.manifest.unsorted,
            Some(l.manifest.layout.clone()),
            l.manifest.consent_told,
            Some(track_status(&l.shared, Kind::Mic)),
            Some(track_status(&l.shared, Kind::System)),
            l.notes.len(),
        ),
        None => (None, None, None, false, None, false, None, None, 0),
    };
    Status {
        phase: r.phase(),
        session_id: sid,
        title,
        memory,
        unsorted,
        layout,
        consent_told: consent,
        elapsed_s: (r.elapsed() * 10.0).round() / 10.0,
        mic,
        system,
        notes,
        shortcut: if r.shortcut_on.load(Ordering::Relaxed) { Some("⌃⌥⌘R") } else { None },
        calendar: r.calendar_on.load(Ordering::Relaxed),
        invited: live.as_ref().and_then(|l| l.manifest.calendar.as_ref()).map(|c| c.invited.clone()).unwrap_or_default(),
    }
}

fn clip(s: &str, n: usize) -> String {
    s.chars().filter(|c| !c.is_control()).take(n).collect::<String>().trim().to_string()
}

#[derive(Deserialize, Default)]
pub struct StartArgs {
    pub title: Option<String>,
    pub memory: Option<String>,
    /// "Decide later": no project now; `memory` is ignored when this is true
    pub unsorted: Option<bool>,
    pub layout: Option<String>,
    pub user_name: Option<String>,
    pub consent_told: Option<bool>,
    pub attendees: Option<Vec<String>>,
    pub local_date: Option<String>,
    /// cg212: open the floating bar for this recording (the page sends the Settings › Calls switch;
    /// absent = yes)
    pub show_bar: Option<bool>,
}

/// The validated manifest a start would write (pure: tested).
pub fn manifest_for(id: &str, args: &StartArgs, now: SystemTime) -> Manifest {
    let layout = args.layout.as_deref().filter(|l| LAYOUTS.contains(l)).unwrap_or("auto").to_string();
    let title = args.title.as_deref().map(|t| clip(t, 140)).filter(|t| !t.is_empty()).unwrap_or_else(|| "Call".into());
    let user = args.user_name.as_deref().map(|t| clip(t, 80)).filter(|t| !t.is_empty()).unwrap_or_else(|| "Me".into());
    let unsorted = args.unsorted.unwrap_or(false);
    let memory = if unsorted { None } else { args.memory.as_deref().map(|t| clip(t, 120)).filter(|t| !t.is_empty()) };
    let attendees = args
        .attendees
        .clone()
        .unwrap_or_default()
        .iter()
        .map(|a| clip(a, 120))
        .filter(|a| !a.is_empty())
        .take(30)
        .collect();
    let local_date = args
        .local_date
        .as_deref()
        .filter(|d| d.len() == 10 && d.as_bytes()[4] == b'-' && d.as_bytes()[7] == b'-' && d.chars().filter(|c| c.is_ascii_digit()).count() == 8)
        .map(str::to_string);
    Manifest {
        v: 1,
        id: id.into(),
        title,
        memory,
        unsorted,
        layout,
        user_name: user,
        consent_told: args.consent_told.unwrap_or(false),
        attendees,
        calendar: None,
        local_date,
        started_at: session::iso_utc(now),
        stopped_at: None,
        chunk_secs: CHUNK_SECS,
        sample_rate: 16_000,
        state: "recording".into(),
        duration_s: 0.0,
        pauses: vec![],
        mic: TrackInfo::default(),
        system: TrackInfo::default(),
        mic_muted: vec![],
    }
}

fn rec(app: &AppHandle) -> tauri::State<'_, Recorder> {
    app.state::<Recorder>()
}

/// The recorder's phase, for callers outside this module (the updater). Idle when not set up.
pub(crate) fn current_phase(app: &AppHandle) -> Phase {
    app.try_state::<Recorder>().map(|r| r.phase()).unwrap_or(Phase::Idle)
}

/// A session that is live or being stopped must not be discarded. Pure: tested.
fn discard_blocked(live: Option<&str>, stopping: Option<&str>, id: &str) -> bool {
    live == Some(id) || stopping == Some(id)
}

/// Remove a session folder that `cg_rec_start` just made, but only if it holds nothing except the
/// manifest it wrote (never a recording). Pure file work: tested.
fn remove_fresh_session(dir: &std::path::Path) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    // the manifest, or a track folder the writer made that holds nothing yet
    let only_manifest = entries.filter_map(|e| e.ok()).all(|e| {
        matches!(e.file_name().to_str(), Some("session.json") | Some("session.json.tmp"))
            || (e.file_type().map(|t| t.is_dir()).unwrap_or(false)
                && std::fs::read_dir(e.path()).map(|mut d| d.next().is_none()).unwrap_or(false))
    });
    if only_manifest {
        let _ = std::fs::remove_dir_all(dir);
    }
}

/// Undo a start that got as far as the clock: back to idle, folder removed if still empty.
fn rollback_start(clock: &Mutex<Machine>, dir: &std::path::Path) {
    lock(clock).finished();
    remove_fresh_session(dir);
}

// ── the menu-bar item ────────────────────────────────────────────────────────────────────────

fn clock_text(s: f64) -> String {
    let t = s as u64;
    if t >= 3600 {
        format!("{}:{:02}:{:02}", t / 3600, (t % 3600) / 60, t % 60)
    } else {
        format!("{:02}:{:02}", t / 60, t % 60)
    }
}

// AppKit's status bar may only be touched on the main thread: Stop runs on a worker thread (and the
// menu item's Stop on its own thread), and removing the item there crashed the app (SIGTRAP in
// NSStatusBar _removeStatusItem). Every tray call is therefore hopped onto the main thread.
fn tray_show(app: &AppHandle) {
    let a = app.clone();
    let _ = app.run_on_main_thread(move || tray_show_main(&a));
}

fn tray_show_main(app: &AppHandle) {
    use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
    use tauri::tray::TrayIconBuilder;
    if app.tray_by_id(TRAY_ID).is_some() {
        return;
    }
    let build = || -> tauri::Result<()> {
        let head = MenuItem::with_id(app, "rec-head", "Recording this call — on this Mac only", false, None::<&str>)?;
        let pause = MenuItem::with_id(app, "rec-pause", "Pause / resume", true, None::<&str>)?;
        let stop = MenuItem::with_id(app, "rec-stop", "Stop recording", true, None::<&str>)?;
        let show = MenuItem::with_id(app, "rec-show", "Show CanonGraph", true, None::<&str>)?;
        let sep = PredefinedMenuItem::separator(app)?;
        let menu = Menu::with_items(app, &[&head, &sep, &pause, &stop, &show])?;
        let mut b = TrayIconBuilder::with_id(TRAY_ID)
            .title("● REC 00:00")
            .tooltip("CanonGraph is recording a call")
            .menu(&menu)
            .show_menu_on_left_click(true)
            .on_menu_event(|app, ev| match ev.id().as_ref() {
                "rec-pause" => {
                    let r = rec(app);
                    let ph = r.phase();
                    let _ = if ph == Phase::Paused { do_resume(app) } else { do_pause(app) };
                }
                "rec-stop" => {
                    let app2 = app.clone();
                    std::thread::spawn(move || {
                        let _ = do_stop(&app2);
                    });
                }
                "rec-show" => show_window(app),
                _ => {}
            });
        if let Some(icon) = app.default_window_icon() {
            b = b.icon(icon.clone());
        }
        b.build(app)?;
        Ok(())
    };
    if let Err(e) = build() {
        eprintln!("recording menu-bar item: {e}");
    }
}

fn tray_hide(app: &AppHandle) {
    let a = app.clone();
    let _ = app.run_on_main_thread(move || {
        let _ = a.remove_tray_by_id(TRAY_ID);
    });
}

fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// While a recording is live: the status to the page 4×/s, the menu-bar clock once a second.
fn spawn_ticker(app: AppHandle) {
    std::thread::Builder::new()
        .name("cg-rec-ticker".into())
        .spawn(move || {
            let mut n = 0u64;
            let mut end = micwatch::EndWatch::default();
            let mut saw_call = false;
            loop {
                let r = rec(&app);
                let st = status_of(&r);
                let live = matches!(st.phase, Phase::Recording | Phase::Paused);
                let _ = app.emit("rec://status", &st);
                if !live {
                    return;
                }
                // The call ended (its app let go of the microphone and went silent): stop, exactly
                // as the menu bar's Stop does. Paused counts too: a paused call that ends is over.
                if n % (micwatch::POLL_S * 4) == 0 {
                    let over = end.step(micwatch::sound_procs().as_deref(), now_s() as u64);
                    if end.saw_call() && !saw_call {
                        saw_call = true;
                        offer_trace("end: a call app is on the microphone");
                    }
                    if over {
                        offer_trace("end: the call app left the microphone, stopping the recording");
                        let _ = app.emit("rec://call-ended", ());
                        let app2 = app.clone();
                        std::thread::spawn(move || {
                            if let Err(e) = do_stop(&app2) {
                                offer_trace(&format!("end: stop failed: {e}"));
                            }
                        });
                        return;
                    }
                }
                if n % 4 == 0 {
                    let label = if st.phase == Phase::Paused { "❚❚ PAUSED" } else { "● REC" };
                    let title = format!("{label} {}", clock_text(st.elapsed_s));
                    let a = app.clone();
                    let _ = app.run_on_main_thread(move || {
                        if let Some(t) = a.tray_by_id(TRAY_ID) {
                            let _ = t.set_title(Some(title));
                        }
                    });
                }
                n += 1;
                std::thread::sleep(std::time::Duration::from_millis(250));
            }
        })
        .ok();
}

// ── the actions (also reached from the menu bar) ─────────────────────────────────────────────

fn do_pause(app: &AppHandle) -> Result<Status, String> {
    let r = rec(app);
    lock(&r.clock).pause(r.now()).map_err(|e| e.message().to_string())?;
    if let Some(l) = lock(&r.live).as_mut() {
        l.shared.paused.store(true, Ordering::SeqCst);
        l.manifest.state = "paused".into();
        l.manifest.pauses = lock(&r.clock).pauses().iter().map(Into::into).collect();
        let _ = session::save(&l.dir, &l.manifest);
    }
    let st = status_of(&r);
    let _ = app.emit("rec://status", &st);
    Ok(st)
}

fn do_resume(app: &AppHandle) -> Result<Status, String> {
    let r = rec(app);
    lock(&r.clock).resume(r.now()).map_err(|e| e.message().to_string())?;
    if let Some(l) = lock(&r.live).as_mut() {
        l.shared.paused.store(false, Ordering::SeqCst);
        l.manifest.state = "recording".into();
        l.manifest.pauses = lock(&r.clock).pauses().iter().map(Into::into).collect();
        let _ = session::save(&l.dir, &l.manifest);
    }
    let st = status_of(&r);
    let _ = app.emit("rec://status", &st);
    Ok(st)
}

/// What the final record says about a track. The live error clears once writing works again, but a
/// stretch that was dropped stays said. Pure: tested.
fn final_track_error(live: Option<String>, lost: bool) -> Option<String> {
    live.or_else(|| lost.then(|| "part of this track may be missing: the disk was full for a while".to_string()))
}

/// The plain message when the final record could not be written (a full disk, usually). Pure: tested.
fn stop_save_failed(e: &std::io::Error) -> String {
    format!("The recording was closed, but it could not be saved ({e}). Free some space; it will be offered again under Calls to finish later.")
}

/// Stop: close both tracks, write the final manifest ("stopped"), drop the menu-bar item, and tell
/// the page (`rec://stopped`) so it hands the session to the engine. Blocking (joins the writers).
fn do_stop(app: &AppHandle) -> Result<Manifest, String> {
    let r = rec(app);
    let dur = lock(&r.clock).stop(r.now()).map_err(|e| e.message().to_string())?;
    let taken = {
        let mut live = lock(&r.live);
        *lock(&r.stopping) = live.as_ref().map(|l| l.manifest.id.clone());
        live.take()
    };
    let Some(mut l) = taken else {
        lock(&r.clock).finished();
        *lock(&r.stopping) = None;
        return Err("nothing is being recorded".into());
    };
    if let Some(c) = l.capture.take() {
        c.stop();
    }
    l.manifest.mic = TrackInfo {
        device: lock(&l.shared.mic.device).clone(),
        ok: l.shared.mic.heard.load(Ordering::Relaxed),
        error: final_track_error(lock(&l.shared.mic.error).clone(), l.shared.mic.write_lost.load(Ordering::Relaxed)),
    };
    l.manifest.system = TrackInfo {
        device: lock(&l.shared.system.device).clone(),
        ok: l.shared.system.heard.load(Ordering::Relaxed),
        error: final_track_error(lock(&l.shared.system.error).clone(), l.shared.system.write_lost.load(Ordering::Relaxed)),
    };
    l.manifest.pauses = lock(&r.clock).pauses().iter().map(Into::into).collect();
    l.mute.close(dur);
    l.manifest.mic_muted = l.mute.spans();
    l.manifest.duration_s = (dur * 10.0).round() / 10.0;
    l.manifest.stopped_at = Some(session::iso_utc(SystemTime::now()));
    l.manifest.state = "stopped".into();
    let saved = session::save_synced(&l.dir, &l.manifest).and_then(|_| session::save_notes(&l.dir, &l.notes));
    *lock(&r.stopping) = None;
    lock(&r.clock).finished();
    let _ = sync_mute_shortcut(app);
    tray_hide(app);
    let _ = app.emit("rec://status", &status_of(&r));
    // "stopped" goes to the page only when the record says so on disk: the page hands the session to
    // the engine, which reads the file. On a failed save the file still says "recording"; the session
    // stays on disk and is offered again (as interrupted) in the Calls tab.
    if let Err(e) = saved {
        bar::on_stop(app);
        return Err(stop_save_failed(&e));
    }
    let _ = app.emit("rec://stopped", &l.manifest);
    bar::on_stop(app);
    Ok(l.manifest)
}

// ── commands ────────────────────────────────────────────────────────────────────────────────

#[tauri::command]
pub fn cg_rec_status(app: AppHandle) -> Status {
    status_of(&rec(&app))
}

#[tauri::command]
pub async fn cg_rec_start(app: AppHandle, args: StartArgs) -> Result<Status, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let r = rec(&app);
        {
            let live = lock(&r.live);
            if live.is_some() {
                return Err(machine::Refused::AlreadyRecording.message().to_string());
            }
        }
        let hex: String = (0..6).map(|_| format!("{:x}", rand::thread_rng().gen_range(0..16u8))).collect();
        let id = session::new_id(SystemTime::now(), &hex);
        let dir = session::dir_of(&session::root(), &id);
        let mut m = manifest_for(&id, &args, SystemTime::now());
        // The Mac's calendar (when the person allowed it): the meeting this recording is inside of
        // gives the title (unless one was typed), the people invited and when the meeting began.
        // Read on this Mac, offline; failing to read it changes nothing.
        if calendar::access() == "granted" {
            let now = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
            if let Some(ev) = calendar::meeting_at(&calendar::events_overlapping(now), now) {
                if args.title.as_deref().map(|t| clip(t, 140).is_empty()).unwrap_or(true) && !ev.title.is_empty() {
                    m.title = ev.title.clone();
                }
                m.calendar = Some(ev);
            }
        }
        if let Err(e) = session::save_synced(&dir, &m) {
            remove_fresh_session(&dir);
            return Err(format!("could not create the recording folder: {e}"));
        }
        if let Err(e) = lock(&r.clock).start(r.now()) {
            // refused (a double press, or the last call still being saved): leave no folder behind
            remove_fresh_session(&dir);
            return Err(e.message().to_string());
        }
        let shared = Arc::new(Shared {
            stop: AtomicBool::new(false),
            paused: AtomicBool::new(false),
            clock: r.clock.clone(),
            t0: r.t0,
            mic: Default::default(),
            system: Default::default(),
        });
        #[cfg(target_os = "macos")]
        let want_system = capture::system_audio_supported();
        #[cfg(not(target_os = "macos"))]
        let want_system = false;
        let cap = match Capture::start(shared.clone(), &dir, CHUNK_SECS, want_system) {
            Ok(c) => c,
            Err(e) => {
                // a thread could not start: the clock goes back to idle so Start works again
                rollback_start(&r.clock, &dir);
                return Err(e);
            }
        };
        *lock(&r.live) = Some(Live { dir, manifest: m, notes: Vec::new(), capture: Some(cap), shared, mute: mute::MuteLog::default() });
        tray_show(&app);
        spawn_ticker(app.clone());
        bar::on_start(&app, args.show_bar.unwrap_or(true));
        if let Err(e) = sync_mute_shortcut(&app) {
            eprintln!("recorder: {e}");
        }
        Ok(status_of(&r))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Mute or unmute the person's side (CanonGraph's own mute: the microphone track is written as
/// silence of the same length; the system's input volume and the call app are not touched). The
/// spans go to session.json at once, so a crash keeps them.
fn do_set_muted(app: &AppHandle, muted: bool) -> Result<Status, String> {
    let r = rec(app);
    {
        let at = r.elapsed();
        let mut live = lock(&r.live);
        let l = live.as_mut().ok_or("nothing is being recorded")?;
        if l.mute.set(muted, at) {
            l.shared.mic.muted.store(muted, Ordering::SeqCst);
            l.manifest.mic_muted = l.mute.spans();
            session::save(&l.dir, &l.manifest).map_err(|e| e.to_string())?;
        }
    }
    let st = status_of(&r);
    let _ = app.emit("rec://status", &st);
    Ok(st)
}

#[tauri::command]
pub fn cg_rec_set_mic_muted(app: AppHandle, muted: bool) -> Result<Status, String> {
    do_set_muted(&app, muted)
}

/// ⌃⌥⌘M: mute / unmute my side from any app (off until Settings › Calls turns it on).
pub const MUTE_SHORTCUT: &str = "Control+Alt+Super+KeyM";

/// Is this the mute shortcut (and not the record one)? Pure: tested.
pub fn is_mute_shortcut(s: &tauri_plugin_global_shortcut::Shortcut) -> bool {
    MUTE_SHORTCUT.parse::<tauri_plugin_global_shortcut::Shortcut>().map(|m| m == *s).unwrap_or(false)
}

/// cg220: the mute shortcut is held only while a call records (Recording or Paused) and the person
/// turned it on; at any other time ⌃⌥⌘M belongs to the other apps. Pure: tested.
pub fn mute_shortcut_held(wanted: bool, phase: Phase) -> bool {
    wanted && matches!(phase, Phase::Recording | Phase::Paused)
}

/// Register or release ⌃⌥⌘M to match `mute_shortcut_held` (at start, at stop, when the switch changes).
fn sync_mute_shortcut(app: &AppHandle) -> Result<(), String> {
    use tauri_plugin_global_shortcut::GlobalShortcutExt;
    let r = rec(app);
    let want = mute_shortcut_held(r.mute_shortcut_on.load(Ordering::SeqCst), r.phase());
    let gs = app.global_shortcut();
    let on = gs.is_registered(MUTE_SHORTCUT);
    if want && !on {
        gs.register(MUTE_SHORTCUT).map_err(|e| format!("the shortcut ⌃⌥⌘M could not be registered: {e}"))?;
    } else if !want && on {
        gs.unregister(MUTE_SHORTCUT).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Settings › Calls: turn the mute shortcut on or off. It is registered only while a call records;
/// turning it on when nothing records tries it once (register, release) so a shortcut that is taken
/// is reported now, not silently at the next call.
#[tauri::command]
pub fn cg_rec_mute_shortcut(app: AppHandle, enable: bool) -> Result<bool, String> {
    use tauri_plugin_global_shortcut::GlobalShortcutExt;
    let r = rec(&app);
    let was = r.mute_shortcut_on.swap(enable, Ordering::SeqCst);
    if enable && !was && !mute_shortcut_held(true, r.phase()) {
        let gs = app.global_shortcut();
        if !gs.is_registered(MUTE_SHORTCUT) {
            gs.register(MUTE_SHORTCUT).map_err(|e| {
                r.mute_shortcut_on.store(false, Ordering::SeqCst);
                format!("the shortcut ⌃⌥⌘M could not be registered: {e}")
            })?;
            let _ = gs.unregister(MUTE_SHORTCUT);
        }
    }
    sync_mute_shortcut(&app)?;
    Ok(enable)
}

#[tauri::command]
pub fn cg_rec_pause(app: AppHandle) -> Result<Status, String> {
    do_pause(&app)
}

#[tauri::command]
pub fn cg_rec_resume(app: AppHandle) -> Result<Status, String> {
    do_resume(&app)
}

#[tauri::command]
pub async fn cg_rec_stop(app: AppHandle) -> Result<Manifest, String> {
    tauri::async_runtime::spawn_blocking(move || do_stop(&app)).await.map_err(|e| e.to_string())?
}

#[derive(Deserialize, Default)]
pub struct UpdateArgs {
    pub title: Option<String>,
    pub memory: Option<String>,
    /// true: "Decide later" (no project); a non-empty `memory` sets it back to false
    pub unsorted: Option<bool>,
    pub layout: Option<String>,
    pub consent_told: Option<bool>,
}

/// Where the live call goes (pure: tested). "Decide later" clears the project; naming a project
/// clears "Decide later".
pub fn apply_destination(m: &mut Manifest, memory: Option<&str>, unsorted: Option<bool>) {
    if unsorted == Some(true) {
        m.unsorted = true;
        m.memory = None;
        return;
    }
    if let Some(name) = memory {
        let name = clip(name, 120);
        m.memory = if name.is_empty() { None } else { Some(name) };
        if m.memory.is_some() {
            m.unsorted = false;
        }
    }
    if unsorted == Some(false) {
        m.unsorted = false;
    }
}

/// Change what the live call is (its title, the memory it goes to, the summary layout, the
/// consent statement) while it records.
#[tauri::command]
pub fn cg_rec_update(app: AppHandle, args: UpdateArgs) -> Result<Status, String> {
    let r = rec(&app);
    {
        let mut live = lock(&r.live);
        let l = live.as_mut().ok_or("nothing is being recorded")?;
        if let Some(t) = args.title.as_deref().map(|t| clip(t, 140)).filter(|t| !t.is_empty()) {
            l.manifest.title = t;
        }
        apply_destination(&mut l.manifest, args.memory.as_deref(), args.unsorted);
        if let Some(lay) = args.layout.as_deref().filter(|x| LAYOUTS.contains(x)) {
            l.manifest.layout = lay.to_string();
        }
        if let Some(c) = args.consent_told {
            l.manifest.consent_told = c;
        }
        session::save(&l.dir, &l.manifest).map_err(|e| e.to_string())?;
    }
    Ok(status_of(&r))
}

/// A note typed during the call, stamped with the call time it was written at.
#[tauri::command]
pub fn cg_rec_note(app: AppHandle, text: String, at_s: Option<f64>) -> Result<Note, String> {
    let r = rec(&app);
    let now = r.elapsed();
    let mut live = lock(&r.live);
    let l = live.as_mut().ok_or("nothing is being recorded")?;
    if l.notes.len() >= session::MAX_NOTES {
        return Err("this call has the most notes one call can hold".into());
    }
    let text = session::clean_note(&text).ok_or("the note is empty")?;
    // the page may stamp a note at the moment typing began (never in the future)
    let at = at_s.filter(|a| a.is_finite() && *a >= 0.0 && *a <= now).unwrap_or(now);
    let id: String = (0..8).map(|_| format!("{:x}", rand::thread_rng().gen_range(0..16u8))).collect();
    let n = Note { id, at_s: (at * 10.0).round() / 10.0, text };
    l.notes.push(n.clone());
    l.notes.sort_by(|a, b| a.at_s.partial_cmp(&b.at_s).unwrap_or(std::cmp::Ordering::Equal));
    session::save_notes(&l.dir, &l.notes).map_err(|e| e.to_string())?;
    Ok(n)
}

#[tauri::command]
pub fn cg_rec_note_edit(app: AppHandle, id: String, text: Option<String>) -> Result<Vec<Note>, String> {
    let r = rec(&app);
    let mut live = lock(&r.live);
    let l = live.as_mut().ok_or("nothing is being recorded")?;
    match text.as_deref().and_then(session::clean_note) {
        Some(t) => {
            let n = l.notes.iter_mut().find(|n| n.id == id).ok_or("no such note")?;
            n.text = t;
        }
        None => l.notes.retain(|n| n.id != id), // empty = delete
    }
    session::save_notes(&l.dir, &l.notes).map_err(|e| e.to_string())?;
    Ok(l.notes.clone())
}

#[tauri::command]
pub fn cg_rec_notes(app: AppHandle) -> Vec<Note> {
    lock(&rec(&app).live).as_ref().map(|l| l.notes.clone()).unwrap_or_default()
}

/// Recordings stopped (or interrupted by a crash) that the engine has not taken yet.
#[tauri::command]
pub fn cg_rec_pending(app: AppHandle) -> Vec<Manifest> {
    let r = rec(&app);
    let live = lock(&r.live).as_ref().map(|l| l.manifest.id.clone()).or_else(|| lock(&r.stopping).clone());
    session::recover_all(&session::root(), live.as_deref())
}

/// Deleting a recording is irreversible, and this command is reachable from the page directly (not
/// only through `cg_call`), so it asks the person in the same native dialog as the engine's
/// `calls/recording/discard` route (confirm.rs) — a script in the page cannot skip it.
#[tauri::command]
pub async fn cg_rec_discard(app: AppHandle, id: String) -> Result<(), String> {
    {
        let r = rec(&app);
        let live = lock(&r.live).as_ref().map(|l| l.manifest.id.clone());
        let stopping = lock(&r.stopping).clone();
        if discard_blocked(live.as_deref(), stopping.as_deref(), &id) {
            return Err("stop the recording first".into());
        }
    }
    if let Some(prompt) = crate::confirm::build_prompt("POST /api/v1/calls/recording/discard", None) {
        if !crate::confirm::ask(crate::confirm::NativeAsker(app), prompt).await {
            return Err(crate::proxy::cancelled_error());
        }
    }
    session::discard(&session::root(), &id).map_err(|e| e.to_string())
}

#[derive(Serialize)]
pub struct PermissionReply {
    #[serde(flatten)]
    pub p: permissions::Permissions,
    pub calendar: &'static str,
}

#[tauri::command]
pub fn cg_rec_permissions() -> PermissionReply {
    PermissionReply { p: permissions::status(), calendar: calendar::access() }
}

#[tauri::command]
pub fn cg_rec_request_mic() -> PermissionReply {
    permissions::request_microphone();
    cg_rec_permissions()
}

#[tauri::command]
pub fn cg_rec_open_settings(pane: String) -> Result<(), String> {
    permissions::open_settings(&pane)
}

/// Turn the global shortcut on or off (Settings › Calls; off until recording is turned on).
#[tauri::command]
pub fn cg_rec_shortcut(app: AppHandle, enable: bool) -> Result<bool, String> {
    use tauri_plugin_global_shortcut::GlobalShortcutExt;
    let r = rec(&app);
    let gs = app.global_shortcut();
    let on = gs.is_registered(SHORTCUT);
    if enable && !on {
        gs.register(SHORTCUT).map_err(|e| format!("the shortcut ⌃⌥⌘R could not be registered: {e}"))?;
    } else if !enable && on {
        gs.unregister(SHORTCUT).map_err(|e| e.to_string())?;
    }
    r.shortcut_on.store(enable, Ordering::Relaxed);
    Ok(enable)
}

/// The shortcut's handler (registered with the plugin in main.rs): bring the window forward and let
/// the page decide (start with the last settings, or stop).
pub fn on_shortcut(app: &AppHandle, shortcut: &tauri_plugin_global_shortcut::Shortcut) {
    if is_mute_shortcut(shortcut) {
        // only while a call records; no window is brought forward
        let now = status_of(&rec(app)).mic.map(|m| m.muted).unwrap_or(false);
        if matches!(rec(app).phase(), Phase::Recording | Phase::Paused) {
            let _ = do_set_muted(app, !now);
        }
        return;
    }
    show_window(app);
    let _ = app.emit("rec://shortcut", &status_of(&rec(app)));
}

/// Opt in to (or out of) the calendar offer. Turning it on asks macOS for calendar access once.
#[tauri::command]
pub fn cg_rec_calendar(app: AppHandle, enable: bool) -> &'static str {
    let r = rec(&app);
    r.calendar_on.store(enable, Ordering::SeqCst);
    if !enable {
        return calendar::access();
    }
    if calendar::access() == "not_determined" {
        calendar::request_access();
    }
    if !r.calendar_thread.swap(true, Ordering::SeqCst) {
        let app2 = app.clone();
        std::thread::Builder::new()
            .name("cg-rec-calendar".into())
            .spawn(move || loop {
                let r = rec(&app2);
                if r.calendar_on.load(Ordering::SeqCst) && r.phase() == Phase::Idle {
                    let now = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
                    let events = calendar::events_now(now);
                    let offer = {
                        let offered = lock(&r.offered);
                        calendar::to_offer(&events, now, &offered)
                    };
                    for m in offer {
                        lock(&r.offered).insert(m.id.clone());
                        show_offer(&app2, m);
                    }
                }
                std::thread::sleep(std::time::Duration::from_secs(30));
            })
            .ok();
    }
    calendar::access()
}

const OFFER_WINDOW: &str = "meeting-offer";
/// The offer goes away by itself after this, closed from here so it never depends on the page.
const OFFER_SHOWN_S: u64 = 45;
/// A calendar offer and the microphone noticing the same meeting are one offer.
const SAME_MEETING_S: i64 = 300;

fn now_s() -> i64 {
    SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

/// A short trace of the call offer, for diagnosing a pop-up that does not respond:
/// ~/Library/Logs/CanonGraph/offer.log (kept under 64 KB). Never holds meeting titles or names.
fn offer_trace(what: &str) {
    use std::io::Write;
    let Some(home) = std::env::var_os("HOME") else { return };
    let dir = std::path::Path::new(&home).join("Library/Logs/CanonGraph");
    if std::fs::create_dir_all(&dir).is_err() {
        return;
    }
    let path = dir.join("offer.log");
    if std::fs::metadata(&path).map(|m| m.len() > 64 * 1024).unwrap_or(false) {
        let _ = std::fs::remove_file(&path);
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let thread = std::thread::current().name().unwrap_or("?").to_string();
        let _ = writeln!(f, "{} [{}] {}", now_s(), thread, what);
    }
}

/// The small window above whatever the person is doing. It takes no focus: a call may be starting
/// and typing must not land here. Calling it `meeting-offer` matters: closing any window but the
/// main one must not stop the engine (main.rs, `on_window_event`).
fn show_offer(app: &AppHandle, m: calendar::Meeting) {
    let r = rec(app);
    *lock(&r.offer) = Some(m.clone());
    *lock(&r.last_offer) = now_s();
    let _ = app.emit("rec://meeting", &m);
    if app.get_webview_window(OFFER_WINDOW).is_some() {
        return;
    }
    const W: f64 = 340.0;
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|d| d.size().to_logical::<f64>(d.scale_factor()).width - W - 16.0)
        .unwrap_or(100.0);
    let built = tauri::WebviewWindowBuilder::new(app, OFFER_WINDOW, tauri::WebviewUrl::App("index.html?offer=1".into()))
        .title("CanonGraph")
        .inner_size(W, 112.0)
        .position(x, 44.0)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .visible_on_all_workspaces(true)
        .skip_taskbar(true)
        .focused(false)
        // macOS swallows the first click on a window of an app in the background (it only
        // activates the app); a pop-up that never takes focus must take that click as a press
        .accept_first_mouse(true)
        .build();
    if let Err(e) = built {
        eprintln!("recorder: no offer window: {e}");
        offer_trace(&format!("show: build failed: {e}"));
        return;
    }
    offer_trace("show: window built");
    let app2 = app.clone();
    let shown = *lock(&r.last_offer);
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs(OFFER_SHOWN_S));
        let r = rec(&app2);
        if *lock(&r.last_offer) == shown {      // a newer offer runs its own clock
            lock(&r.offer).take();
            match app2.get_webview_window(OFFER_WINDOW) {
                Some(w) => offer_trace(&format!("timer: close -> {:?}", w.close())),
                None => offer_trace("timer: no window to close"),
            }
        }
    });
}

/// What the offer window shows.
#[tauri::command]
pub fn cg_rec_offer(app: AppHandle) -> Option<calendar::Meeting> {
    offer_trace("page: asked what to show");
    lock(&rec(&app).offer).clone()
}

/// The person answered the offer (or it timed out). Record brings the app up with the form ready;
/// the recording itself still starts from there, after the consent notice on a first use.
#[tauri::command]
pub async fn cg_rec_offer_answer(app: AppHandle, record: bool) {
    offer_trace(&format!("page: answered record={record}"));
    let m = lock(&rec(&app).offer).take();
    match app.get_webview_window(OFFER_WINDOW) {
        Some(w) => offer_trace(&format!("answer: close -> {:?}", w.close())),
        None => offer_trace("answer: no window to close"),
    }
    if !record {
        return;
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
    let _ = app.emit("rec://meeting-accept", &m);
}

/// Turn the microphone offer on or off. Reads no sound and asks macOS for nothing.
#[tauri::command]
pub fn cg_rec_mic_watch(app: AppHandle, enable: bool) {
    let r = rec(&app);
    r.mic_on.store(enable, Ordering::SeqCst);
    if !enable || r.mic_thread.swap(true, Ordering::SeqCst) {
        return;
    }
    let app2 = app.clone();
    std::thread::Builder::new()
        .name("cg-rec-mic".into())
        .spawn(move || {
            let mut watch = micwatch::Watch::default();
            loop {
                std::thread::sleep(std::time::Duration::from_secs(micwatch::POLL_S));
                let r = rec(&app2);
                if !r.mic_on.load(Ordering::SeqCst) {
                    watch = micwatch::Watch::default();
                    continue;
                }
                let now = now_s();
                let in_use = micwatch::mic_in_use();
                if watch.step(in_use, r.phase() == Phase::Idle, now as u64)
                    && now - *lock(&r.last_offer) >= SAME_MEETING_S
                {
                    let meeting = calendar::meeting_at(&calendar::events_overlapping(now), now);
                    show_offer(&app2, calendar::Meeting {
                        id: format!("mic-{now}"),
                        title: meeting.as_ref().map(|c| c.title.clone()).unwrap_or_default(),
                        starts_at: now,
                        attendees: meeting.map(|c| c.invited).unwrap_or_default(),
                    });
                }
            }
        })
        .ok();
}

/// App start: manage the recorder. Interrupted sessions are found by `cg_rec_pending` on demand.
pub fn setup(app: &AppHandle) {
    app.manage(Recorder::new());
}

/// App quit while recording: close the chunks so the session is whole (it is offered on next start).
pub fn shutdown(app: &AppHandle) {
    if let Some(r) = app.try_state::<Recorder>() {
        if r.phase() == Phase::Recording || r.phase() == Phase::Paused {
            let _ = do_stop(app);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, UNIX_EPOCH};

    #[test]
    fn decide_later_records_into_no_project_and_survives_a_re_save() {
        // cg155: "Decide later" names no project, even when the page also sent one
        let args = StartArgs { title: Some("Call with Nora Vance".into()), memory: Some("tidewater".into()), unsorted: Some(true), ..Default::default() };
        let mut m = manifest_for("20261120-090000-a1b2c3", &args, UNIX_EPOCH);
        assert!(m.unsorted);
        assert_eq!(m.memory, None);
        // the engine reads `unsorted` from session.json: a save and a load keep it
        let dir = std::env::temp_dir().join(format!("cg-rec-unsorted-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        session::save(&dir, &m).unwrap();
        let raw = std::fs::read_to_string(dir.join("session.json")).unwrap();
        assert!(raw.contains("\"unsorted\": true") || raw.contains("\"unsorted\":true"), "{raw}");
        let back: Manifest = serde_json::from_str(&raw).unwrap();
        assert!(back.unsorted);
        // an older session.json without the key reads as a call with a project
        let mut v: serde_json::Value = serde_json::from_str(&raw).unwrap();
        v.as_object_mut().unwrap().remove("unsorted");
        let old: Manifest = serde_json::from_value(v).unwrap();
        assert!(!old.unsorted);
        let _ = std::fs::remove_dir_all(&dir);
        // choosing a project while it records clears "Decide later"; choosing it again clears the project
        apply_destination(&mut m, Some("tidewater"), None);
        assert_eq!((m.memory.as_deref(), m.unsorted), (Some("tidewater"), false));
        apply_destination(&mut m, None, Some(true));
        assert_eq!((m.memory.as_deref(), m.unsorted), (None, true));
        // a project picked up front stays exactly as before
        let plain = manifest_for("20261120-090000-a1b2c4", &StartArgs { memory: Some("harbor".into()), ..Default::default() }, UNIX_EPOCH);
        assert_eq!((plain.memory.as_deref(), plain.unsorted), (Some("harbor"), false));
    }

    #[test]
    fn a_start_is_validated_into_a_manifest() {
        let args = StartArgs {
            title: Some("  Harbor Foods management call\u{0}  ".into()),
            memory: Some("harbor".into()),
            unsorted: None,
            layout: Some("rm -rf".into()),
            user_name: None,
            consent_told: Some(true),
            attendees: Some(vec!["Dana Kline".into(), "  ".into(), "x".repeat(400)]),
            local_date: Some("2026-09-14".into()),
            show_bar: None,
        };
        let m = manifest_for("20260914-140305-a1b2c3", &args, UNIX_EPOCH + Duration::from_secs(1_789_394_585));
        assert_eq!(m.title, "Harbor Foods management call");
        assert_eq!(m.layout, "auto", "an unknown layout falls back to auto");
        assert_eq!(m.user_name, "Me");
        assert!(m.consent_told);
        assert_eq!(m.attendees.len(), 2);
        assert_eq!(m.attendees[1].chars().count(), 120);
        assert_eq!(m.local_date.as_deref(), Some("2026-09-14"));
        assert_eq!(m.started_at, "2026-09-14T14:03:05Z");
        assert_eq!(m.state, "recording");
        let bad = StartArgs { local_date: Some("14/09/2026".into()), ..Default::default() };
        let m2 = manifest_for("20260914-140305-a1b2c3", &bad, UNIX_EPOCH);
        assert_eq!(m2.local_date, None);
        assert_eq!(m2.title, "Call");
    }

    #[test]
    fn the_mute_shortcut_is_held_only_while_a_call_records() {
        assert!(mute_shortcut_held(true, Phase::Recording));
        assert!(mute_shortcut_held(true, Phase::Paused));
        for p in [Phase::Idle, Phase::Stopping] {
            assert!(!mute_shortcut_held(true, p), "held while {p:?}");
        }
        assert!(!mute_shortcut_held(false, Phase::Recording), "off by default means never held");
        // the switch alone does not register it; start and stop do (sync_mute_shortcut)
        let src = include_str!("mod.rs");
        let start = &src[src.find("pub async fn cg_rec_start").unwrap()..];
        assert!(start[..start.find("\n}\n").unwrap()].contains("sync_mute_shortcut(&app)"));
        let stop = &src[src.find("fn do_stop(").unwrap()..];
        assert!(stop[..stop.find("\n}\n").unwrap()].contains("sync_mute_shortcut(app)"));
    }

    #[test]
    fn s9b_a_recovered_write_error_still_marks_a_track_that_lost_a_stretch() {
        assert_eq!(final_track_error(None, false), None, "a normal track says nothing");
        assert!(final_track_error(None, true).unwrap().contains("may be missing"));
        assert_eq!(final_track_error(Some("x".into()), true).as_deref(), Some("x"), "a live error wins");
    }

    #[test]
    fn s9b_a_failed_final_save_is_not_announced_as_stopped() {
        let src = include_str!("mod.rs");
        let stop = &src[src.find("fn do_stop(").unwrap()..];
        let stop = &stop[..stop.find("\n}\n").unwrap()];
        let failed = stop.find("stop_save_failed").unwrap();
        let announced = stop.find("\"rec://stopped\"").unwrap();
        assert!(failed < announced, "the failure must return before \"stopped\" is sent");
        let msg = stop_save_failed(&std::io::Error::other("no space left on device"));
        assert!(msg.contains("could not be saved") && msg.contains("offered again"));
    }

    #[test]
    fn the_mute_shortcut_is_not_the_record_shortcut() {
        use tauri_plugin_global_shortcut::Shortcut;
        let rec_k: Shortcut = SHORTCUT.parse().unwrap();
        let mute_k: Shortcut = MUTE_SHORTCUT.parse().unwrap();
        assert!(is_mute_shortcut(&mute_k));
        assert!(!is_mute_shortcut(&rec_k));
    }

    #[test]
    fn a_new_manifest_has_no_muted_spans_and_old_files_still_read() {
        let m = manifest_for("20261120-090000-a1b2c3", &StartArgs::default(), UNIX_EPOCH);
        assert!(m.mic_muted.is_empty(), "a recording starts unmuted");
        let mut m2 = m.clone();
        m2.mic_muted = vec![mute::MuteSpan { from_s: 4.0, to_s: Some(9.5) }];
        let raw = serde_json::to_string(&m2).unwrap();
        assert!(raw.contains("\"mic_muted\""), "{raw}");
        let mut v: serde_json::Value = serde_json::from_str(&raw).unwrap();
        v.as_object_mut().unwrap().remove("mic_muted");
        let old: Manifest = serde_json::from_value(v).unwrap();
        assert!(old.mic_muted.is_empty());
    }

    #[test]
    fn the_menu_bar_clock() {
        assert_eq!(clock_text(0.0), "00:00");
        assert_eq!(clock_text(754.9), "12:34");
        assert_eq!(clock_text(3725.0), "1:02:05");
    }
}

#[cfg(test)]
mod s9a_tests {
    use super::*;

    fn tmp(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-s9a-rec-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn s9a_a_refused_start_leaves_no_folder_but_never_removes_audio() {
        let root = tmp("fresh");
        let only = root.join("20261120-090000-aaaaaa");
        std::fs::create_dir_all(&only).unwrap();
        std::fs::write(only.join("session.json"), b"{}").unwrap();
        remove_fresh_session(&only);
        assert!(!only.exists());
        let with_audio = root.join("20261120-090000-bbbbbb");
        std::fs::create_dir_all(with_audio.join("mic")).unwrap();
        std::fs::write(with_audio.join("session.json"), b"{}").unwrap();
        std::fs::write(with_audio.join("mic").join("0001.wav"), b"x").unwrap();
        remove_fresh_session(&with_audio);
        assert!(with_audio.join("mic").join("0001.wav").exists());
        // a track folder the writer made before the start failed, holding nothing
        let empty_track = root.join("20261120-090000-cccccc");
        std::fs::create_dir_all(empty_track.join("mic")).unwrap();
        std::fs::write(empty_track.join("session.json"), b"{}").unwrap();
        remove_fresh_session(&empty_track);
        assert!(!empty_track.exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn s9a_a_stopping_session_cannot_be_discarded() {
        assert!(discard_blocked(Some("a"), None, "a"));
        assert!(discard_blocked(None, Some("a"), "a"));
        assert!(!discard_blocked(Some("a"), Some("b"), "c"));
        assert!(!discard_blocked(None, None, "a"));
    }

    #[test]
    fn s9a_a_failed_start_puts_the_clock_back_to_idle() {
        let root = tmp("clock");
        let dir = root.join("20261120-090000-cccccc");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("session.json"), b"{}").unwrap();
        let clock = Mutex::new(Machine::default());
        lock(&clock).start(1.0).unwrap();
        rollback_start(&clock, &dir);
        assert_eq!(lock(&clock).phase(), Phase::Idle);
        assert!(lock(&clock).start(2.0).is_ok(), "Start works again");
        assert!(!dir.exists());
        let _ = std::fs::remove_dir_all(&root);
    }
}
