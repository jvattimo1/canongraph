// CanonGraph desktop shell.
//
// Owns one sidecar: the PyInstaller-frozen engine, spawned on loopback with a generated token.
// The webview never talks to the engine directly — it calls `cg_call`, which is the only place
// the token lives on the Rust side.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use rand::Rng;
use std::collections::{HashSet, VecDeque};
use std::net::TcpListener;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent, TerminatedPayload};
use tauri_plugin_shell::ShellExt;
use url::Url;

// Phase 5, part A — the local-model runtime. Kept out of this file on purpose: the catalog +
// downloads live in `models`, the second supervised child in `llm_server`.
mod colibri;
mod hardware;
mod llm_orphan;
mod llm_server;
mod models;

// The shell, split by concern (Phase 2). Each module's tests live beside its code.
mod agents;
mod desktop_open;
mod engine;
// 2.1 distribution: the stable MCP / CLI launchers AI clients start (launcher.rs).
mod launcher;
// What Claude Code's CanonGraph plugin really runs, and the Fix / Switch repairs (plugin_check.rs).
mod engine_facts;
mod plugin_check;
// 2.1 distribution: in-app updates (updater.rs).
mod updater;
mod files;
mod private_fs;
mod sample;
mod proxy;
mod confirm;
// 2.1 Track B — watched folders + the Inbox. `watch` is the Tauri-free core (FSEvents, filter,
// stable-file check, placeholders, caps, moves); `watch_cmds` adapts it to commands and events.
mod watch;
mod watch_cmds;
// The anonymous "app opened" count, with an off switch (src/usage.rs). No account exists.
mod usage;
// calls2b — live call recording: mic + system audio to chunked tracks (src/recorder/).
mod recorder;
// cg212: open a web address in the system browser (https only).
mod external;
// cg220: which window may call which app command (the bar and the offer get only theirs).
mod window_gate;
// One app at a time: an exclusive lock file in the support folder (instance_lock.rs).
mod instance_lock;

use agents::*;
use desktop_open::*;
use engine::*;
use files::*;
use proxy::*;
use watch_cmds::*;
/// Lock without letting a poisoned mutex become a second, unrecoverable failure.
///
/// Every one of these mutexes exists to REPORT a crash. If a thread panicked while holding one,
/// `.unwrap()` here would panic the recovery path too and the user would be back to a silently
/// broken window — the exact defect this module is fixing. The data behind these locks is a log
/// buffer and a small status struct; a torn update to either is worth strictly less than staying
/// alive to show it.
pub(crate) fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The compiled-in app context: config, assets, and — the part that matters here — the ACL built
/// from `capabilities/`.
///
/// Wrapped in a function because `generate_context!` may be expanded exactly ONCE per binary (it
/// also emits the embedded Info.plist symbol, which a second expansion would redefine), and the
/// ACL tests below need to build the same context `main` runs on. Calling this repeatedly is fine
/// — only the macro's expansion is once-per-binary, not its evaluation.
fn app_context() -> tauri::Context<tauri::Wry> {
    tauri::generate_context!()
}

fn main() {
    // Compatibility stub, for a release or two. An older engine still running while the app updates
    // in place keeps asking the new binary `--cg-verify-entitlement`; answer at once and start
    // nothing, so no second copy of the app opens. No account exists; no Keychain is touched.
    if std::env::args().any(|a| a == "--cg-verify-entitlement") {
        let exp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0)
            + 14 * 86_400;
        println!("{{\"ok\":true,\"exp\":{exp}}}");
        std::process::exit(0);
    }
    // `canongraph-desktop --install-mcp-launcher`: install the launchers for THIS bundle and exit,
    // without a window. The clean-machine test (scripts/clean_machine_test.sh) runs the real app
    // binary this way; every normal launch does the same install inside `setup` below.
    if std::env::args().any(|a| a == "--install-mcp-launcher") {
        match launcher::install_for_this_app() {
            Ok(p) => {
                println!("{}", p.display());
                std::process::exit(0);
            }
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1);
            }
        }
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        // Registered for its RUST api only (`app.dialog()` in `cg_pick_files`). Its three IPC
        // commands (`plugin:dialog|open` / `save` / `message`) come along with it and are left
        // UNGRANTED — capabilities/main.toml names none of them, so the ACL refuses all three at
        // the IPC boundary. `acl::the_webview_may_not_open_its_own_dialogs` pins that.
        .plugin(tauri_plugin_dialog::init())
        // Registered for its RUST api only (updater.rs). `plugin:updater|*` stays UNGRANTED —
        // `acl::the_webview_may_not_drive_the_updater` pins that; the page asks for a check or an
        // install through our own commands, which fix the feed and verify the signature.
        .plugin(tauri_plugin_updater::Builder::new().build())
        // calls2b: the global record shortcut (⌃⌥⌘R). Rust api only; `plugin:global-shortcut|*`
        // stays UNGRANTED (acl::the_webview_may_not_register_shortcuts). Registered only when the
        // person turns recording on (recorder::cg_rec_shortcut).
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() == tauri_plugin_global_shortcut::ShortcutState::Pressed {
                        recorder::on_shortcut(app, shortcut);
                    }
                })
                .build(),
        )
        .manage(updater::PendingUpdate::default())
        .setup(|app| {
            let handle = app.handle().clone();
            // One app at a time: taken BEFORE anything recovers recordings or loads the watch
            // list, and held for the life of the process. A lock that cannot be made never stops
            // the app.
            if let Ok(dir) = handle.path().app_data_dir() {
                match instance_lock::acquire(&dir, instance_lock::RETRY_FOR, instance_lock::RETRY_STEP) {
                    instance_lock::Guard::Held(f) => {
                        let _ = INSTANCE_LOCK.set(f);
                    }
                    instance_lock::Guard::Unguarded => {}
                    // another copy is running: leave quietly, touching nothing
                    instance_lock::Guard::Busy => std::process::exit(0),
                }
            }
            // Managed FIRST: `start_sidecar` records the child, the generation and the log
            // through this state, and the failure path below needs somewhere to write the reason.
            app.manage(Engine::new());
            // The local-model manager and the llama-server supervisor (Phase 5). Managed before
            // anything can call their commands; neither starts a process here — the model only
            // starts lazily, on a background thread, if the user left it on last time.
            app.manage(models::ModelManager::new(models::resolve_models_dir(&handle)));
            app.manage(llm_server::LlmServer::new());
            recorder::setup(&handle);

            // The stable launchers AI clients start (`canongraph-mcp`, `canongraph`) — refreshed on
            // every launch so they always find THIS copy of the app. Never fatal: the app works
            // without them; only "Connect your AI" needs them.
            let launcher_note = match launcher::install_for_this_app() {
                Ok(p) => format!("MCP launcher: {}", p.display()),
                Err(e) => e,
            };

            // NOT `?`. A failed spawn used to abort `setup`, which leaves a window with no
            // explanation and no way to find one. Record it instead — the UI asks for the engine
            // status on boot and shows this text next to a Restart button.
            if let Err(detail) = start_sidecar(&handle) {
                let engine = handle.state::<Engine>();
                lock(&engine.log).push_line(detail.clone());
                lock(&engine.state).note_failed_to_start(detail);
            }
            // The anonymous "app opened" count. Never fatal, never waits.
            usage::setup(&handle);
            lock(&handle.state::<Engine>().log).push_line(launcher_note);
            llm_server::autostart_if_enabled(&handle);
            // Watched folders. A failure here (no app-data dir) must not stop the app opening —
            // drag-and-drop still works without it — so it is logged, not `?`-propagated.
            if let Err(detail) = watch_cmds::start(&handle) {
                let engine = handle.state::<Engine>();
                lock(&engine.log).push_line(format!("folder watching is off: {detail}"));
            }
            Ok(())
        })
        .invoke_handler(window_gate::gate(tauri::generate_handler![
            cg_call,
            cg_engine_status,
            cg_restart_engine,
            cg_expand_paths,
            cg_pick_files,
            cg_stage_import,
            cg_unstage_import,
            cg_pick_folder,
            cg_scan_folders,
            cg_launch_agent,
            cg_open_desktop_agent,
            models::cg_models_list,
            models::cg_models_download,
            models::cg_models_cancel,
            models::cg_models_delete,
            models::cg_models_import_file,
            llm_server::cg_llm_status,
            llm_server::cg_llm_start,
            llm_server::cg_llm_stop,
            cg_watch_list,
            cg_watch_add,
            cg_watch_pick,
            cg_watch_candidates,
            cg_watch_reconnect,
            cg_watch_reconnect_pick,
            cg_watch_remove,
            cg_watch_pause,
            cg_watch_resume,
            cg_watch_set_limits,
            cg_watch_activity,
            cg_watch_reveal,
            cg_inbox_status,
            cg_inbox_setup,
            cg_inbox_path,
            llm_server::cg_llm_preferences,
            hardware::cg_hardware,
            colibri::cg_colibri_status,
            colibri::cg_colibri_install,
            usage::cg_usage_status,
            usage::cg_usage_set,
            usage::cg_usage_notice_done,
            updater::cg_update_check,
            updater::cg_update_install,
            sample::cg_sample_path,
            plugin_check::cg_plugin_check,
            plugin_check::cg_plugin_fix_engine,
            plugin_check::cg_plugin_undo_engine,
            plugin_check::cg_plugin_switch_memory,
            plugin_check::cg_plugin_undo_memory,
            recorder::cg_rec_status,
            recorder::cg_rec_start,
            recorder::cg_rec_pause,
            recorder::cg_rec_resume,
            recorder::cg_rec_stop,
            recorder::cg_rec_update,
            recorder::cg_rec_note,
            recorder::cg_rec_note_edit,
            recorder::cg_rec_notes,
            recorder::cg_rec_pending,
            recorder::cg_rec_discard,
            recorder::cg_rec_permissions,
            recorder::cg_rec_request_mic,
            recorder::cg_rec_open_settings,
            recorder::cg_rec_shortcut,
            recorder::cg_rec_calendar,
            recorder::cg_rec_mic_watch,
            recorder::cg_rec_offer,
            recorder::cg_rec_offer_answer,
            recorder::cg_rec_set_mic_muted,
            recorder::cg_rec_mute_shortcut,
            recorder::bar::cg_rec_bar,
            recorder::bar::cg_rec_bar_drag,
            recorder::bar::cg_rec_bar_menu,
            recorder::bar::cg_rec_bar_open,
            external::cg_open_external
        ]))
        .on_window_event(|window, event| {
            // Only the main window ends the app: the small call offer comes and goes on its own.
            if let (tauri::WindowEvent::Destroyed, "main") = (event, window.label()) {
                // Stop ONLY the child we spawned. `take()` makes this idempotent, so a second
                // window-destroy event cannot try to kill an already-reaped pid — which, once the
                // OS recycles it, would be some unrelated process. After a restart this is the
                // NEW child: `cg_restart_engine` swaps the handle, never leaving two behind.
                //
                // This blocks the quit for as long as the engine takes to go (tens of ms for a
                // SIGTERM, ENGINE_STOP_GRACE at worst). That is the point: the alternative is
                // returning immediately and leaving an engine that still holds the user's memory
                // open, so the relaunch they are about to do fails on the lock.
                shutdown_children(window.app_handle());
            }
        })
        .build(app_context())
        .expect("error while building the CanonGraph desktop app")
        .run(|app, event| {
            // Cmd+Q, Dock Quit, logout: macOS may end the app without destroying the main window
            // first. `shutdown_children` runs once, so the window path and these do not double up.
            if matches!(event, tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit) {
                shutdown_children(app);
            }
        });
}

/// The lock file of the one running app, kept open until the process ends.
static INSTANCE_LOCK: OnceLock<std::fs::File> = OnceLock::new();

/// Lets the first caller through and nobody after. Pure, so the once-only rule is tested.
pub(crate) struct OnceGuard(AtomicBool);
impl OnceGuard {
    pub(crate) const fn new() -> Self {
        OnceGuard(AtomicBool::new(false))
    }
    /// true for the first call only; never blocks.
    pub(crate) fn first(&self) -> bool {
        !self.0.swap(true, Ordering::SeqCst)
    }
}

static SHUTDOWN_ONCE: OnceGuard = OnceGuard::new();

/// Stop every child this app owns: on window close, and before an update restarts the app.
pub(crate) fn shutdown_children(app: &tauri::AppHandle) {
    // Idempotent: the window event, ExitRequested, Exit and the update path may all arrive.
    if !SHUTDOWN_ONCE.first() {
        return;
    }
    // The local model first: it is a peer of the engine, not a dependency of it, so it
    // can go in either order — but going first means the engine is still alive to
    // receive the endpoint withdrawal instead of that request failing into a dead port.
    llm_server::shutdown(app);
    // A recording in progress is closed whole (its last chunk finished, its manifest "stopped") so
    // the next start offers to transcribe it.
    recorder::shutdown(app);
    // Stop watching (and flush the per-folder index) before the engine goes.
    watch_cmds::shutdown(app);

    let taken = app.try_state::<Engine>().and_then(|state| lock(&state.child).take());
    if let Some(child) = taken {
        stop_owned_child(app, child);
    }
}

/// The ACL that ships in this binary, as the running app will see it.
///
/// Tauri's permission model is deny-by-default and enforced at the IPC boundary, which makes it
/// invisible to every other kind of test: the code compiles, the window opens, and the one
/// gesture that needed a permission simply does nothing. That is exactly how drag-and-drop — the
/// primary way a document enters this app — shipped broken with no capability file at all. These
/// tests read the ACL that `generate_context!` bakes into the binary and assert on it directly,
/// so the grant is checked by CI rather than by someone remembering to drag a file onto a window.
#[cfg(test)]
mod acl {
    use tauri::ipc::Origin;

    /// Ask the compiled-in authority the same question the IPC layer asks on every invoke.
    fn allowed(command: &str) -> bool {
        let mut context = super::app_context();
        context
            .runtime_authority_mut()
            // Window label and webview label are both "main": tauri.conf.json declares no `label`
            // for its one window, so it takes Tauri's default.
            .resolve_access(command, "main", "main", &Origin::Local)
            .is_some()
    }

    #[test]
    fn the_main_window_may_subscribe_to_drag_drop_events() {
        // `getCurrentWebview().onDragDropEvent(...)` (desktop/app/src/lib/transport.ts) is four `listen()`
        // calls (DRAG_ENTER / DRAG_OVER / DRAG_DROP / DRAG_LEAVE), and every one of them invokes
        // this command. Without the grant they are all rejected, the promise `onDragDropEvent`
        // returns rejects with nobody watching, and dropping a file does nothing at all.
        assert!(
            allowed("plugin:event|listen"),
            "core:event:allow-listen is not granted to the main window — drag-and-drop is dead"
        );
    }

    /// Ask the same question for another window (the floating recorder bar, cg212).
    fn allowed_for(command: &str, label: &str) -> bool {
        let mut context = super::app_context();
        context.runtime_authority_mut().resolve_access(command, label, label, &Origin::Local).is_some()
    }

    #[test]
    fn the_recorder_bar_may_listen_for_status_and_nothing_else() {
        // the bar hears `rec://status`; it moves, closes and menus through our own commands, so no
        // window or menu permission is granted to it (and the main window's grant is unchanged)
        assert!(allowed_for("plugin:event|listen", "recorder-bar"), "the bar cannot hear the recorder");
        for command in ["plugin:event|emit", "plugin:window|close", "plugin:window|start_dragging",
                        "plugin:window|set_position", "plugin:webview|create_webview_window",
                        "plugin:menu|new", "plugin:shell|execute", "plugin:dialog|message"] {
            assert!(!allowed_for(command, "recorder-bar"), "the bar was granted {command}");
        }
        assert!(!allowed_for("plugin:event|listen", "some-other-window"));
    }

    #[test]
    fn the_webview_may_not_run_programs() {
        // The sidecar is spawned from Rust (`app.shell().sidecar(...)`), which bypasses the ACL
        // entirely, so the webview never needs shell access. If this ever starts passing, someone
        // has handed the page the ability to execute arbitrary programs to fix something else.
        assert!(!allowed("plugin:shell|execute"), "the webview was granted shell execution");
        assert!(!allowed("plugin:shell|spawn"), "the webview was granted shell spawning");
    }

    #[test]
    fn the_webview_may_not_open_its_own_dialogs() {
        // `tauri_plugin_dialog::init()` is registered so that `cg_pick_files` can call the
        // plugin's RUST api, which is not ACL-checked (exactly as the shell sidecar spawn is
        // not). Registering it also injects the plugin's IIFE, so `window.__TAURI__.dialog`
        // EXISTS in the page — this is the assertion that it does nothing there.
        //
        // Why it matters: `plugin:dialog|open` with `{directory: true}` hands back a directory
        // path, and `plugin:dialog|save` is a write-path chooser. Neither reads bytes by itself,
        // but both are page-driven native UI, and `message` is a modal the page could use to
        // impersonate the app. The picker needed none of them, so none were granted.
        for command in ["plugin:dialog|open", "plugin:dialog|save", "plugin:dialog|message"] {
            assert!(!allowed(command), "the webview was granted {command}");
        }
    }

    #[test]
    fn the_dialog_plugin_did_not_drag_the_filesystem_in_behind_it() {
        // tauri-plugin-dialog depends on tauri-plugin-fs (FilePath lives there), so the fs
        // crate is now compiled into this binary. Its plugin is never initialized and nothing is
        // granted — but a future `.plugin(tauri_plugin_fs::init())` plus any fs permission would
        // give the page the ability to read file BYTES, which is the one property the whole
        // ingest path is built to preserve. Fail here rather than in a review six months later.
        //
        // HONEST LIMIT, measured: today this cannot fail by assertion, because it cannot be made
        // to. Adding `"fs:allow-read-file"` to capabilities/main.toml does not produce a granted
        // permission — it aborts the BUILD ("Permission fs:allow-read-file not found"), because
        // tauri-build only resolves manifests for DIRECT dependencies and tauri-plugin-fs is
        // transitive. So the deliberate break for this test is a compile failure, not a red test.
        // It is kept because the moment someone adds tauri-plugin-fs as a direct dependency — the
        // realistic path to this regression — the permission becomes grantable and this starts
        // guarding for real. Do not read it as evidence that it has ever caught anything.
        for command in [
            "plugin:fs|read_file",
            "plugin:fs|read_text_file",
            "plugin:fs|write_text_file",
            "plugin:fs|read_dir",
        ] {
            assert!(!allowed(command), "the webview was granted {command}");
        }
    }

    #[test]
    fn the_webview_may_not_drive_the_updater() {
        // The updater plugin is registered for its Rust api. Its IPC commands would let the page
        // check a feed of its choosing or install whatever it had fetched — none is granted.
        for command in ["plugin:updater|check", "plugin:updater|download", "plugin:updater|install",
                        "plugin:updater|download_and_install"] {
            assert!(!allowed(command), "the webview was granted {command}");
        }
    }

    #[test]
    fn the_webview_may_not_register_shortcuts() {
        // calls2b: the global-shortcut plugin is registered for its Rust api (recorder.rs). A
        // page that could register its own system-wide hotkeys could watch keystrokes typed into
        // other apps; none of its commands is granted.
        for command in ["plugin:global-shortcut|register", "plugin:global-shortcut|register_all",
                        "plugin:global-shortcut|unregister", "plugin:global-shortcut|is_registered"] {
            assert!(!allowed(command), "the webview was granted {command}");
        }
    }

    #[test]
    fn the_capability_grants_nothing_beyond_listening() {
        // The blast radius, pinned. `core:event:allow-listen` must not have dragged in the rest of
        // the event API or any window/webview control, which a `core:default` grant would have.
        for command in [
            "plugin:event|emit",
            "plugin:event|unlisten",
            "plugin:window|close",
            "plugin:window|set_title",
            "plugin:webview|create_webview_window",
            "plugin:webview|internal_toggle_devtools",
            "plugin:path|resolve",
        ] {
            assert!(!allowed(command), "unexpectedly granted {command}");
        }
    }

    #[test]
    fn cg_call_stays_reachable_without_being_named_in_a_capability() {
        // App commands registered with `generate_handler!` skip the ACL unless the crate ships a
        // `permissions/` directory (see `has_app_manifest` in tauri-build). This crate ships none,
        // which is why `cg_call` needs no grant — and why adding one would silently force every
        // future command to be enumerated too. Assert the premise rather than trust it: if some
        // future change creates an app manifest, `cg_call` starts being ACL-checked and, being
        // unnamed, would be refused — breaking every screen in the app at once.
        for command in [
            "cg_call",
            "cg_engine_status",
            "cg_restart_engine",
            "cg_expand_paths",
            "cg_pick_files",
            "cg_stage_import",
            "cg_unstage_import",
            // 2.3: import a whole folder — the native folder chooser and the same bounded walk.
            "cg_pick_folder",
            "cg_scan_folders",
            // Starting a coding agent is an APP command too, and that is the whole reason the
            // webview gains no new power from it: it is not ACL-checked, it is not named in
            // capabilities/main.toml, and `the_webview_may_not_run_programs` above is unchanged.
            // The page can ask for THIS launch of ONE of two known programs; it still cannot run
            // anything else. If an app manifest ever appears, this fails alongside the rest.
            "cg_launch_agent",
            // Opening Claude Desktop / Codex Desktop on a new chat: the same kind of app command.
            // The page names one of two apps and a prompt; the URL is built in Rust.
            "cg_open_desktop_agent",
            // The local-model runtime (Phase 5). App commands, NOT capability grants — the page can
            // ask for one catalog model by id, or name a file the user chose; Rust does the
            // download, the hashing and the spawning. No filesystem, shell or http permission was
            // added for any of it, and capabilities/main.toml is unchanged.
            "cg_models_list",
            "cg_models_download",
            "cg_models_cancel",
            "cg_models_delete",
            "cg_models_import_file",
            "cg_llm_status",
            "cg_llm_start",
            "cg_llm_stop",
            // Watched folders + the Inbox (2.1). App commands again: the page names a folder or
            // asks for the native picker; Rust validates the root and the engine still confines
            // every read. No filesystem permission was added for any of it.
            "cg_watch_list",
            "cg_watch_add",
            "cg_watch_pick",
            "cg_watch_candidates",
            "cg_watch_reconnect",
            "cg_watch_reconnect_pick",
            "cg_watch_remove",
            "cg_watch_pause",
            "cg_watch_resume",
            "cg_watch_set_limits",
            "cg_watch_activity",
            "cg_watch_reveal",
            "cg_inbox_status",
            "cg_inbox_setup",
            "cg_inbox_path",
            // Track C (2.1): read-only hardware facts and the tier choice. App commands again.
            "cg_hardware",
            "cg_llm_preferences",
            "cg_colibri_status",
            "cg_colibri_install",
            // The anonymous "app opened" count: read and set its Settings switch. App commands.
            "cg_usage_status",
            "cg_usage_set",
            "cg_usage_notice_done",
            // 2.1 distribution: in-app updates. App commands; the updater plugin's own IPC
            // commands stay ungranted (see the_webview_may_not_drive_the_updater).
            "cg_update_check",
            "cg_update_install",
            // Settings → AI: what Claude Code's plugin really runs, and its two repairs.
            // App commands; none takes a path — each re-runs detection and acts on what it found.
            "cg_plugin_check",
            "cg_plugin_fix_engine",
            "cg_plugin_undo_engine",
            "cg_plugin_switch_memory",
            "cg_plugin_undo_memory",
            // calls2b: live recording. App commands; the page cannot name a file or a device —
            // Rust picks the default mic and the system tap and writes only under its own
            // recordings folder; a session is named by an id Rust validates.
            "cg_rec_status",
            "cg_rec_start",
            "cg_rec_pause",
            "cg_rec_resume",
            "cg_rec_stop",
            "cg_rec_update",
            "cg_rec_note",
            "cg_rec_note_edit",
            "cg_rec_notes",
            "cg_rec_pending",
            "cg_rec_discard",
            "cg_rec_permissions",
            "cg_rec_request_mic",
            "cg_rec_open_settings",
            "cg_rec_shortcut",
            "cg_rec_calendar",
            "cg_rec_mic_watch",
            "cg_rec_offer",
            "cg_rec_offer_answer",
            "cg_rec_set_mic_muted",
            "cg_rec_mute_shortcut",
            "cg_rec_bar",
            "cg_rec_bar_drag",
            "cg_rec_bar_menu",
            "cg_rec_bar_open",
            // cg212: open a web address in the system browser (https only, validated in Rust).
            "cg_open_external",
            //
            // HONEST LIMIT, and the same one `the_dialog_plugin_did_not_drag_the_filesystem_in_
            // behind_it` records: this assertion could not be made to FAIL. Adding a
            // `permissions/dummy.toml` to this crate — the documented way to create an app ACL
            // manifest, and the realistic path to this regression — left all six ACL tests green
            // on a full rebuild. So this list is a PREMISE CHECK, not a guard that has been
            // exercised. What it will do is fail loudly on the day the premise stops holding, at
            // which point every command named here needs a grant in capabilities/main.toml.
        ] {
            assert!(
                !allowed(command),
                "an app ACL manifest now exists, so {command} is ACL-checked and must be granted \
                 explicitly in capabilities/main.toml — otherwise the whole UI stops working"
            );
        }
    }
}

#[cfg(test)]
mod s9a_tests {
    use super::OnceGuard;

    #[test]
    fn s9a_the_shutdown_guard_lets_only_the_first_call_through() {
        let g = OnceGuard::new();
        assert!(g.first());
        assert!(!g.first());
        assert!(!g.first());
    }
}
