//! Which window may call which app command (cg220).
//!
//! WHY. App commands registered with `generate_handler!` are not ACL-checked (capabilities/main.toml
//! explains why this crate has no app manifest), so before this gate EVERY webview of the app could
//! call EVERY command: the small call-offer window and the floating recorder bar (cg212) could call
//! `cg_call` (the engine proxy, the user's whole memory with an admin token), the file and folder
//! commands, `cg_open_external`, `cg_launch_agent` and the rest. Both small windows load the same
//! bundled page and only need a handful of recorder commands, so they get exactly those. The main
//! window keeps everything; a window with any other label gets nothing.
//!
//! The check runs in Rust on the label of the webview that sent the call (set by the shell when it
//! built the window; the page cannot change it), before the command runs.

use tauri::ipc::Invoke;
use tauri::Runtime;

/// The floating recorder bar (recorder/bar.rs, page `RecorderBar.svelte`): its status, pause /
/// resume, stop, mute my side, and its own drag, menu and "Open".
pub const BAR_COMMANDS: &[&str] = &[
    "cg_rec_status",
    "cg_rec_pause",
    "cg_rec_resume",
    "cg_rec_stop",
    "cg_rec_set_mic_muted",
    "cg_rec_bar_drag",
    "cg_rec_bar_menu",
    "cg_rec_bar_open",
];

/// The call offer (recorder/mod.rs `show_offer`, page `MeetingOffer.svelte`): read the offer, answer it.
pub const OFFER_COMMANDS: &[&str] = &["cg_rec_offer", "cg_rec_offer_answer"];

pub const MAIN_WINDOW: &str = "main";
pub const OFFER_WINDOW: &str = "meeting-offer";

/// May the webview labelled `label` call the app command `command`? (pure: tested)
pub fn may_invoke(label: &str, command: &str) -> bool {
    match label {
        MAIN_WINDOW => true,
        l if l == crate::recorder::bar::BAR_WINDOW => BAR_COMMANDS.contains(&command),
        OFFER_WINDOW => OFFER_COMMANDS.contains(&command),
        _ => false,
    }
}

/// Wrap the app's command handler so a call from a window that may not make it is refused before
/// the command runs.
pub fn gate<R: Runtime, H>(handler: H) -> impl Fn(Invoke<R>) -> bool + Send + Sync + 'static
where
    H: Fn(Invoke<R>) -> bool + Send + Sync + 'static,
{
    move |invoke: Invoke<R>| {
        let label = invoke.message.webview_ref().label().to_string();
        let command = invoke.message.command().to_string();
        if !may_invoke(&label, &command) {
            invoke.resolver.reject(format!("{command} cannot be called from this window"));
            return true;
        }
        handler(invoke)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_bar_and_the_offer_get_only_their_recorder_commands() {
        for c in BAR_COMMANDS {
            assert!(may_invoke("recorder-bar", c), "{c}");
        }
        for c in ["cg_call", "cg_open_external", "cg_pick_files", "cg_expand_paths", "cg_stage_import",
                  "cg_launch_agent", "cg_rec_start", "cg_rec_discard", "cg_rec_bar", "cg_rec_mute_shortcut",
                  "cg_usage_set", "cg_update_install", "cg_watch_add"] {
            assert!(!may_invoke("recorder-bar", c), "the bar may call {c}");
            assert!(!may_invoke("meeting-offer", c), "the offer may call {c}");
        }
        assert!(may_invoke("meeting-offer", "cg_rec_offer_answer"));
        assert!(!may_invoke("meeting-offer", "cg_rec_stop"));
        assert!(may_invoke("main", "cg_call") && may_invoke("main", "cg_open_external"));
        assert!(!may_invoke("some-other-window", "cg_rec_status"));
    }

    #[test]
    fn the_labels_are_the_ones_the_shell_builds() {
        assert_eq!(crate::recorder::bar::BAR_WINDOW, "recorder-bar");
        let rec = include_str!("recorder/mod.rs");
        assert!(rec.contains(&format!("const OFFER_WINDOW: &str = \"{OFFER_WINDOW}\";")));
        // every command a small window may call is a registered command
        let main = include_str!("main.rs");
        for c in BAR_COMMANDS.iter().chain(OFFER_COMMANDS) {
            assert!(main.contains(&format!("::{c},")) || main.contains(&format!("::{c}\n")), "{c} is not registered");
        }
        // and the app's handler goes through the gate
        assert!(main.contains("window_gate::gate(tauri::generate_handler!["), "the gate is not wired");
    }

    // A real IPC round trip on Tauri's mock runtime: the gate refuses before the command runs.
    #[tauri::command]
    fn cg_call() -> &'static str {
        "engine"
    }
    #[tauri::command]
    fn cg_rec_status() -> &'static str {
        "status"
    }

    fn ask(app: &tauri::App<tauri::test::MockRuntime>, label: &str, cmd: &str) -> Result<String, String> {
        use tauri::Manager;
        let w = match app.get_webview_window(label) {
            Some(w) => w,
            None => tauri::WebviewWindowBuilder::new(app, label, Default::default()).build().unwrap(),
        };
        let res = tauri::test::get_ipc_response(
            &w,
            tauri::webview::InvokeRequest {
                cmd: cmd.into(),
                callback: tauri::ipc::CallbackFn(0),
                error: tauri::ipc::CallbackFn(1),
                url: "tauri://localhost".parse().unwrap(),
                body: tauri::ipc::InvokeBody::default(),
                headers: Default::default(),
                invoke_key: tauri::test::INVOKE_KEY.to_string(),
            },
        );
        res.map(|b| b.deserialize::<String>().unwrap()).map_err(|e| e.to_string())
    }

    #[test]
    fn a_call_from_the_bar_to_the_engine_is_refused_over_ipc() {
        let app = tauri::test::mock_builder()
            .invoke_handler(gate(tauri::generate_handler![cg_call, cg_rec_status]))
            .build(tauri::test::mock_context(tauri::test::noop_assets()))
            .unwrap();
        assert_eq!(ask(&app, "main", "cg_call").as_deref(), Ok("engine"));
        assert_eq!(ask(&app, "recorder-bar", "cg_rec_status").as_deref(), Ok("status"));
        let e = ask(&app, "recorder-bar", "cg_call").unwrap_err();
        assert!(e.contains("cannot be called from this window"), "{e}");
        assert!(ask(&app, "meeting-offer", "cg_rec_status").is_err());
    }
}
