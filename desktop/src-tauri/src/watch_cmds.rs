// Watched folders + the CanonGraph Inbox — the Tauri side: commands, the `watch://activity`
// event, the inbox folder, and the engine link. The logic lives in `watch.rs`; this file only
// adapts it to the app.
//
// PRIVILEGE. Like every command in this app these are APP commands (not ACL-checked, no
// capability grant — see `acl::cg_call_stays_reachable_without_being_named_in_a_capability`).
// The webview gains no filesystem power: it names a folder (or has the native picker name one),
// Rust validates it (`watch::validate_watch_root` — never the home folder, nothing hidden, not
// ~/Library outside the cloud-drive folders), and the ENGINE still confines every read to the
// ingest roots. Paths go out to the page as strings; bytes never do.

use super::*;
use crate::watch::{self, Activity, EngineErr, EngineLink, InboxPref, WatchKind, WatchView, Watcher};
use serde_json::{json, Value};
use std::sync::Arc;

/// The one event this module emits. Listened to with the `core:event:allow-listen` grant the app
/// already has (no new capability).
pub(crate) const WATCH_ACTIVITY_EVENT: &str = "watch://activity";

/// The Inbox's parent folder, in the user's home: visible, obvious, and easy to drag to.
pub(crate) const INBOX_DIR_NAME: &str = "CanonGraph Inbox";

pub(crate) struct WatchState(pub(crate) Arc<Watcher>);

/// The watcher's way into the engine: the same port, token, URL validation and pooled client
/// `cg_call` uses, from a plain thread (the watcher's worker), blocking on the async runtime.
pub(crate) struct TauriLink {
    app: tauri::AppHandle,
}

impl TauriLink {
    fn call(&self, path: &str, body: Option<Value>) -> Result<Value, EngineErr> {
        let (port, token) = {
            let Some(engine) = self.app.try_state::<Engine>() else {
                return Err(EngineErr::Unavailable("the app is shutting down".into()));
            };
            let st = lock(&engine.state);
            if let EngineStatus::Stopped { detail } = &st.status {
                return Err(EngineErr::Unavailable(detail.clone()));
            }
            (st.port, st.token.clone())
        };
        let url = resolve_api_url(port, path)
            .map_err(|e| EngineErr::Http { status: 400, body: json!({"error": e}) })?;
        let client = http_client().map_err(EngineErr::Unavailable)?;
        let timeout = request_timeout(url.path());
        let app = self.app.clone();
        tauri::async_runtime::block_on(async move {
            let req = match &body {
                Some(b) => client.post(url).json(b),
                None => client.get(url),
            };
            let res = req
                .timeout(timeout)
                .header("Authorization", format!("Bearer {token}"))
                .send()
                .await
                .map_err(|e| EngineErr::Unavailable(e.to_string()))?;
            if let Some(engine) = app.try_state::<Engine>() {
                lock(&engine.state).note_reachable();
            }
            let status = res.status().as_u16();
            let text = res.text().await.map_err(|e| EngineErr::Unavailable(e.to_string()))?;
            let v: Value = serde_json::from_str(&text).unwrap_or_else(|_| json!({ "error": text }));
            if status >= 400 {
                return Err(EngineErr::Http { status, body: v });
            }
            Ok(v)
        })
    }
}

impl EngineLink for TauriLink {
    fn get(&self, path_and_query: &str) -> Result<Value, EngineErr> {
        self.call(path_and_query, None)
    }
    fn post(&self, path: &str, body: Value) -> Result<Value, EngineErr> {
        self.call(path, Some(body))
    }
}

fn home_dir() -> Result<PathBuf, String> {
    std::env::var_os("HOME").map(PathBuf::from).ok_or_else(|| "no home folder".to_string())
}

pub(crate) fn inbox_root() -> Result<PathBuf, String> {
    Ok(home_dir()?.join(INBOX_DIR_NAME))
}

/// Start the watcher at app setup. Watches persist in the app-data dir; nothing is watched until
/// the user adds a folder or accepts the Inbox.
pub(crate) fn start(app: &tauri::AppHandle) -> Result<(), String> {
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("no app data directory: {e}"))?
        .join("watch");
    let emitter = app.clone();
    let sink: watch::Sink = Arc::new(move |a: &Activity| {
        let _ = emitter.emit(WATCH_ACTIVITY_EVENT, a);
    });
    let link = Arc::new(TauriLink { app: app.clone() });
    let core = watch::Core::new(dir, watch::Tuning::default(), link, sink);
    app.manage(WatchState(Watcher::start(core)));
    Ok(())
}

pub(crate) fn shutdown(app: &tauri::AppHandle) {
    if let Some(w) = app.try_state::<WatchState>() {
        w.0.shutdown();
    }
}

// ── views ───────────────────────────────────────────────────────────────────────────────────

#[derive(serde::Serialize)]
pub(crate) struct InboxView {
    /// "unasked" | "accepted" | "declined"
    state: String,
    root: String,
    exists: bool,
}

#[derive(serde::Serialize)]
pub(crate) struct WatchListing {
    watches: Vec<WatchView>,
    inbox: InboxView,
}

#[derive(serde::Serialize)]
pub(crate) struct InboxPath {
    path: String,
    /// False until the user accepted the Inbox on the first-run card.
    enabled: bool,
    exists: bool,
    watch_id: Option<String>,
}

fn inbox_view(pref: &InboxPref) -> InboxView {
    let root = pref.root.clone().map(PathBuf::from).or_else(|| inbox_root().ok()).unwrap_or_default();
    InboxView { state: pref.state.clone(), exists: root.is_dir(), root: root.to_string_lossy().into_owned() }
}

fn w(state: &tauri::State<'_, WatchState>) -> Arc<Watcher> {
    state.0.clone()
}

/// Run a closure that may touch the filesystem or the engine off the async runtime (and off the
/// main thread): `TauriLink` blocks on the runtime, which must not happen on one of its workers.
async fn blocking<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| format!("internal error: {e}"))?
}

// ── commands ────────────────────────────────────────────────────────────────────────────────

#[tauri::command]
pub(crate) fn cg_watch_list(state: tauri::State<'_, WatchState>) -> WatchListing {
    let core = lock(&state.0.core);
    WatchListing { watches: core.views(), inbox: inbox_view(&core.inbox()) }
}

#[tauri::command]
pub(crate) async fn cg_watch_add(state: tauri::State<'_, WatchState>, path: String, memory: String) -> Result<WatchView, String> {
    let watcher = w(&state);
    blocking(move || {
        let root = watch::validate_watch_root(Path::new(&path), &home_dir()?)?;
        watcher.add(&root, &memory, WatchKind::Folder)
    })
    .await
}

/// "Add a folder…" through the NATIVE picker — the macOS-blessed way to grant access to a folder
/// under Desktop/Documents/Downloads (the TCC prompt, if any, is tied to this user gesture).
#[tauri::command]
pub(crate) async fn cg_watch_pick(app: tauri::AppHandle, state: tauri::State<'_, WatchState>, memory: String)
    -> Result<Option<WatchView>, String> {
    let watcher = w(&state);
    blocking(move || {
        let picked = app.dialog().file().set_title("Choose a folder for CanonGraph to watch").blocking_pick_folder();
        let Some(picked) = picked else { return Ok(None) };
        let path = picked.into_path().map_err(|e| format!("that folder cannot be used: {e}"))?;
        let root = watch::validate_watch_root(&path, &home_dir()?)?;
        watcher.add(&root, &memory, WatchKind::Folder).map(Some)
    })
    .await
}

/// Where a vanished watched folder may have gone (a cloud drive that rebuilt its folders). The
/// probing is stats and directory listings only, outside the lock, within a fixed budget.
#[tauri::command]
pub(crate) async fn cg_watch_candidates(state: tauri::State<'_, WatchState>, id: String) -> Result<Vec<watch::Candidate>, String> {
    let watcher = w(&state);
    blocking(move || {
        let (root, sample) = lock(&watcher.core).candidates(&id);
        if root.as_os_str().is_empty() || root.exists() {
            return Ok(Vec::new());
        }
        let home = home_dir()?;
        let found = watch::find_moved_root(&root, &sample, watch::FIND_BUDGET);
        // Offer only what a reconnect would accept: a legal watch folder that no other watch of the
        // project already covers. The rest is dropped silently.
        let core = lock(&watcher.core);
        Ok(core.offerable(&id, found, &home))
    })
    .await
}

/// "Reconnect": the same watch, pointed at where the folder is now.
#[tauri::command]
pub(crate) async fn cg_watch_reconnect(state: tauri::State<'_, WatchState>, id: String, path: String, force: Option<bool>)
    -> Result<watch::Reconnect, String> {
    let watcher = w(&state);
    blocking(move || {
        let root = watch::validate_watch_root(Path::new(&path), &home_dir()?)?;
        watcher.reconnect(&id, &root, force.unwrap_or(false))
    })
    .await
}

/// "Choose folder…" for a watch whose folder moved: the native picker, then reconnect to it.
/// None when the person cancels.
#[tauri::command]
pub(crate) async fn cg_watch_reconnect_pick(app: tauri::AppHandle, state: tauri::State<'_, WatchState>, id: String)
    -> Result<Option<watch::Reconnect>, String> {
    let watcher = w(&state);
    blocking(move || {
        let picked = app.dialog().file().set_title("Choose where this folder is now").blocking_pick_folder();
        let Some(picked) = picked else { return Ok(None) };
        let path = picked.into_path().map_err(|e| format!("that folder cannot be used: {e}"))?;
        let root = watch::validate_watch_root(&path, &home_dir()?)?;
        watcher.reconnect(&id, &root, false).map(Some)
    })
    .await
}

#[tauri::command]
pub(crate) async fn cg_watch_remove(state: tauri::State<'_, WatchState>, id: String) -> Result<(), String> {
    let watcher = w(&state);
    blocking(move || watcher.remove(&id)).await
}

#[tauri::command]
pub(crate) async fn cg_watch_pause(state: tauri::State<'_, WatchState>, id: String) -> Result<(), String> {
    let watcher = w(&state);
    blocking(move || {
        lock(&watcher.core).set_paused(&id, true)?;
        watcher.disarm(&id);
        Ok(())
    })
    .await
}

#[tauri::command]
pub(crate) async fn cg_watch_resume(state: tauri::State<'_, WatchState>, id: String) -> Result<(), String> {
    let watcher = w(&state);
    blocking(move || {
        lock(&watcher.core).set_paused(&id, false)?;
        watcher.disarm(&id);
        watcher.arm(&id);
        Ok(())
    })
    .await
}

/// The answer to the over-cap prompt ("watch all N anyway") or the too-large one ("include files
/// up to N MB").
#[tauri::command]
pub(crate) async fn cg_watch_set_limits(state: tauri::State<'_, WatchState>, id: String, over_cap_ok: Option<bool>,
                                         max_file_mb: Option<u64>) -> Result<(), String> {
    let watcher = w(&state);
    blocking(move || lock(&watcher.core).set_limits(&id, over_cap_ok, max_file_mb)).await
}

#[tauri::command]
pub(crate) fn cg_watch_activity(state: tauri::State<'_, WatchState>, limit: Option<usize>) -> Vec<Activity> {
    lock(&state.0.core).activity(limit.unwrap_or(100).min(watch::ACTIVITY_CAPACITY))
}

/// "Reveal in Finder" for a watched folder or the Inbox. Only paths this module owns can be
/// opened — the page cannot use this to open an arbitrary location.
#[tauri::command]
pub(crate) async fn cg_watch_reveal(state: tauri::State<'_, WatchState>, id: Option<String>, memory: Option<String>)
    -> Result<(), String> {
    let watcher = w(&state);
    blocking(move || {
        let target = match (id, memory) {
            (Some(id), _) => lock(&watcher.core).specs().into_iter().find(|s| s.id == id).map(|s| PathBuf::from(s.path)),
            (None, Some(m)) => Some(inbox_root()?.join(watch::inbox_folder_name(&m))),
            (None, None) => Some(inbox_root()?),
        }
        .ok_or("no such watched folder")?;
        if !target.is_dir() {
            return Err(format!("{} does not exist", target.display()));
        }
        std::process::Command::new("/usr/bin/open").arg(&target).status().map_err(|e| e.to_string())?;
        Ok(())
    })
    .await
}

#[tauri::command]
pub(crate) fn cg_inbox_status(state: tauri::State<'_, WatchState>) -> InboxView {
    inbox_view(&lock(&state.0.core).inbox())
}

/// The first-run card's answer. `accept`: create `~/CanonGraph Inbox/<memory>/` for each memory
/// named and watch each one. Declining is remembered so the card is not shown again.
#[tauri::command]
pub(crate) async fn cg_inbox_setup(state: tauri::State<'_, WatchState>, accept: bool, memories: Vec<String>)
    -> Result<InboxView, String> {
    let watcher = w(&state);
    blocking(move || {
        let root = inbox_root()?;
        if !accept {
            let mut core = lock(&watcher.core);
            core.set_inbox(InboxPref { state: "declined".into(), root: Some(root.to_string_lossy().into_owned()) })?;
            return Ok(inbox_view(&core.inbox()));
        }
        std::fs::create_dir_all(&root).map_err(|e| format!("could not create {}: {e}", root.display()))?;
        lock(&watcher.core).set_inbox(InboxPref { state: "accepted".into(), root: Some(root.to_string_lossy().into_owned()) })?;
        for m in memories {
            ensure_inbox(&watcher, &root, &m)?;
        }
        Ok(inbox_view(&lock(&watcher.core).inbox()))
    })
    .await
}

fn ensure_inbox(watcher: &Watcher, root: &Path, memory: &str) -> Result<WatchView, String> {
    let dir = root.join(watch::inbox_folder_name(memory));
    std::fs::create_dir_all(&dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    watcher.add(&dir, memory, WatchKind::Inbox)
}

/// The Inbox folder for one memory. When the Inbox is on, this also CREATES and WATCHES it (so a
/// memory created later gets its folder the first time the UI asks); when it is off, it only
/// reports where the folder would be.
#[tauri::command]
pub(crate) async fn cg_inbox_path(state: tauri::State<'_, WatchState>, memory: String) -> Result<InboxPath, String> {
    let watcher = w(&state);
    blocking(move || {
        let pref = lock(&watcher.core).inbox();
        let root = pref.root.clone().map(PathBuf::from).unwrap_or(inbox_root()?);
        let dir = root.join(watch::inbox_folder_name(&memory));
        if pref.state != "accepted" {
            return Ok(InboxPath { path: dir.to_string_lossy().into_owned(), enabled: false, exists: dir.is_dir(), watch_id: None });
        }
        let view = ensure_inbox(&watcher, &root, &memory)?;
        Ok(InboxPath { path: view.spec.path.clone(), enabled: true, exists: true, watch_id: Some(view.spec.id) })
    })
    .await
}
