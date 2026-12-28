//! The floating recorder bar (cg212): a small always-on-top window, about 260 x 44 points, shown
//! while a call records. It is a second VIEW of the one recorder state: it draws what the page's
//! `rec://status` carries (levels, clock, pause, mute: the same status the Calls screen draws) and
//! sends the same commands (`cg_rec_pause`, `cg_rec_resume`, `cg_rec_stop`, `cg_rec_set_mic_muted`).
//! No audio stream of its own, no polling: it costs nothing between status events (4 a second).
//!
//! The window follows the call-offer window's pattern (`show_offer` in mod.rs): built with
//! `WebviewWindowBuilder`, no title bar, always on top, on every Space, never takes focus. The label
//! `recorder-bar` matters: closing any window but `main` must not stop the engine (main.rs).
//!
//! WHERE IT SITS is remembered per display (`recorder-bar.json` beside the recordings folder, as an
//! offset inside that display); a display that is gone puts it at the top centre of the main one.
//! The pure parts (`choose`, `remember`, `parse`, `menu_items`) are tested; the window itself is not
//! built by any test.

use std::collections::BTreeMap;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

use super::machine::Phase;
use crate::lock;

pub const BAR_WINDOW: &str = "recorder-bar";
pub const W: f64 = 260.0;
pub const H: f64 = 44.0;
/// "Saved · Open" stays this long after a stop, then the window closes (from here, not the page).
pub const SAVED_SHOWN_S: u64 = 6;
/// room under the menu bar when the bar is put at the top centre
const TOP_GAP: f64 = 38.0;

/// A display in logical points.
#[derive(Clone, Debug, PartialEq)]
pub struct Display {
    pub key: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

pub fn display_key(name: Option<&str>, w: f64, h: f64) -> String {
    format!("{}@{}x{}", name.unwrap_or("display"), w.round() as i64, h.round() as i64)
}

/// Where the bar was left: the display it was last on, and its offset inside each display used.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
pub struct BarMemory {
    pub last: Option<String>,
    pub spots: BTreeMap<String, (f64, f64)>,
}

/// A tolerant read: anything that is not our file is an empty memory.
pub fn parse(raw: &str) -> BarMemory {
    let m: BarMemory = serde_json::from_str(raw).unwrap_or_default();
    BarMemory {
        last: m.last,
        spots: m.spots.into_iter().filter(|(_, (x, y))| x.is_finite() && y.is_finite()).take(16).collect(),
    }
}

pub fn top_centre(d: &Display) -> (f64, f64) {
    (d.x + ((d.w - W) / 2.0).max(0.0), d.y + TOP_GAP)
}

fn keep_on(d: &Display, x: f64, y: f64) -> (f64, f64) {
    (x.clamp(d.x, (d.x + d.w - W).max(d.x)), y.clamp(d.y, (d.y + d.h - H).max(d.y)))
}

/// Where to open the bar: where it was left when that display is still here, else the top centre
/// of the main display.
pub fn choose(mem: &BarMemory, displays: &[Display], main: &Display) -> (f64, f64) {
    if let Some(d) = mem.last.as_ref().and_then(|k| displays.iter().find(|d| &d.key == k)) {
        if let Some((ox, oy)) = mem.spots.get(&d.key) {
            return keep_on(d, d.x + ox, d.y + oy);
        }
    }
    top_centre(main)
}

/// Note where the bar is now: on the display holding the middle of the bar.
pub fn remember(mem: &mut BarMemory, displays: &[Display], x: f64, y: f64) {
    let (cx, cy) = (x + W / 2.0, y + H / 2.0);
    let Some(d) = displays.iter().find(|d| cx >= d.x && cx < d.x + d.w && cy >= d.y && cy < d.y + d.h) else { return };
    mem.last = Some(d.key.clone());
    mem.spots.insert(d.key.clone(), (x - d.x, y - d.y));
}

/// The bar's menu: (id, label, enabled). The two device lines are text only.
pub fn menu_items(muted: bool, input: Option<&str>, output: Option<&str>) -> Vec<(&'static str, String, bool)> {
    vec![
        ("bar-mute", if muted { "Unmute my side".into() } else { "Mute my side".into() }, true),
        ("bar-open", "Open CanonGraph".into(), true),
        ("bar-in", format!("Input: {}", input.unwrap_or("none")), false),
        ("bar-out", format!("Output: {}", output.unwrap_or("none")), false),
        ("bar-hide", "Hide this bar".into(), true),
    ]
}

// ── state (one per app run) ──────────────────────────────────────────────────────────────────

struct BarState {
    /// Settings › Calls: "Show the floating bar while recording"
    wanted: bool,
    /// "Hide this bar" was chosen for the recording now on
    hidden: bool,
    mem: BarMemory,
    loaded: bool,
    last_write: Option<Instant>,
    /// bumped at each stop: an old close timer never closes a newer bar
    generation: u64,
}

fn state() -> &'static Mutex<BarState> {
    static S: OnceLock<Mutex<BarState>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(BarState { wanted: true, hidden: false, mem: BarMemory::default(), loaded: false, last_write: None, generation: 0 }))
}

fn memory_path() -> std::path::PathBuf {
    let root = super::session::root();
    root.parent().map(|p| p.to_path_buf()).unwrap_or(root).join("recorder-bar.json")
}

fn load_memory(st: &mut BarState) {
    if !st.loaded {
        st.loaded = true;
        st.mem = std::fs::read_to_string(memory_path()).map(|r| parse(&r)).unwrap_or_default();
    }
}

fn save_memory(mem: &BarMemory) {
    if let Ok(raw) = serde_json::to_string(mem) {
        let _ = std::fs::write(memory_path(), raw);
    }
}

fn displays(app: &AppHandle) -> (Vec<Display>, Option<Display>) {
    let conv = |m: &tauri::window::Monitor| {
        let f = m.scale_factor();
        let p = m.position().to_logical::<f64>(f);
        let s = m.size().to_logical::<f64>(f);
        Display { key: display_key(m.name().map(String::as_str), s.width, s.height), x: p.x, y: p.y, w: s.width, h: s.height }
    };
    let all: Vec<Display> = app.available_monitors().map(|v| v.iter().map(conv).collect()).unwrap_or_default();
    let main = app.primary_monitor().ok().flatten().map(|m| conv(&m)).or_else(|| all.first().cloned());
    (all, main)
}

// ── the window ───────────────────────────────────────────────────────────────────────────────

/// Open the bar for the recording now on, unless it is switched off, hidden, or already open.
pub fn open(app: &AppHandle) {
    {
        let st = lock(state());
        if !st.wanted || st.hidden {
            return;
        }
    }
    if app.get_webview_window(BAR_WINDOW).is_some() {
        return;
    }
    let (all, main) = displays(app);
    let spot = {
        let mut st = lock(state());
        load_memory(&mut st);
        main.as_ref().map(|m| choose(&st.mem, &all, m))
    };
    let (x, y) = spot.unwrap_or((100.0, TOP_GAP));
    let built = tauri::WebviewWindowBuilder::new(app, BAR_WINDOW, tauri::WebviewUrl::App("index.html?recorder-bar=1".into()))
        .title("CanonGraph recording")
        .inner_size(W, H)
        .position(x, y)
        .resizable(false)
        .decorations(false)
        .shadow(true)
        .always_on_top(true)
        .visible_on_all_workspaces(true)
        .skip_taskbar(true)
        // public NSWindow sharingType = none where macOS honours it (see the report)
        .content_protected(true)
        // never takes focus: typing must not land here while a call starts
        .focused(false)
        // the first click on a window of a background app is a press, not just an activation
        .accept_first_mouse(true)
        .build();
    let w = match built {
        Ok(w) => w,
        Err(e) => {
            eprintln!("recorder: no bar window: {e}");
            return;
        }
    };
    let app2 = app.clone();
    w.on_window_event(move |ev| {
        if let tauri::WindowEvent::Moved(p) = ev {
            on_moved(&app2, p.x as f64, p.y as f64);
        }
    });
    w.on_menu_event(|w, ev| on_menu(w.app_handle(), ev.id().as_ref()));
    #[cfg(target_os = "macos")]
    polish(&w);
}

fn on_moved(app: &AppHandle, px: f64, py: f64) {
    let Some(win) = app.get_webview_window(BAR_WINDOW) else { return };
    let f = win.scale_factor().unwrap_or(1.0);
    let (x, y) = (px / f, py / f);
    let (all, _) = displays(app);
    let mut st = lock(state());
    remember(&mut st.mem, &all, x, y);
    // a drag fires many moves: write at most about once a second (the close writes the last one)
    if st.last_write.map(|t| t.elapsed() > Duration::from_secs(1)).unwrap_or(true) {
        st.last_write = Some(Instant::now());
        save_memory(&st.mem);
    }
}

/// Close the bar now (and keep where it was).
pub fn close(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(BAR_WINDOW) {
        {
            let st = lock(state());
            save_memory(&st.mem);
        }
        let _ = w.close();
    }
}

/// A recording started: the page says whether the setting is on; a new recording shows the bar again.
pub fn on_start(app: &AppHandle, show: bool) {
    {
        let mut st = lock(state());
        st.wanted = show;
        st.hidden = false;
    }
    open(app);
}

/// A recording stopped: the bar says "Saved · Open" for a few seconds, then closes.
pub fn on_stop(app: &AppHandle) {
    if app.get_webview_window(BAR_WINDOW).is_none() {
        return;
    }
    let gen = {
        let mut st = lock(state());
        st.generation += 1;
        st.generation
    };
    let app2 = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(SAVED_SHOWN_S));
        let newer = lock(state()).generation != gen;
        let recording = matches!(app2.state::<super::Recorder>().phase(), Phase::Recording | Phase::Paused);
        if !newer && !recording {
            close(&app2);
        }
    });
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        "bar-mute" => {
            let muted = super::status_of(&app.state::<super::Recorder>()).mic.map(|m| m.muted).unwrap_or(false);
            let _ = super::do_set_muted(app, !muted);
        }
        "bar-open" => open_main(app),
        "bar-hide" => {
            lock(state()).hidden = true;
            close(app);
        }
        _ => {}
    }
}

fn open_main(app: &AppHandle) {
    super::show_window(app);
}

/// The window's polish through public AppKit calls on the main thread: rounded corners (the content
/// view's layer is clipped; no transparent-window private API), above the floating level, on every
/// Space and beside full-screen windows, and left out of window cycling. Failing to find the window
/// leaves a plain, working window.
#[cfg(target_os = "macos")]
fn polish(w: &tauri::WebviewWindow) {
    use objc2::runtime::{AnyClass, AnyObject, Bool};
    use objc2::msg_send;
    let win = w.clone();
    let _ = w.run_on_main_thread(move || {
        let Ok(ptr) = win.ns_window() else { return };
        if ptr.is_null() {
            return;
        }
        let ns: *mut AnyObject = ptr.cast();
        // SAFETY: `ns` is this window's NSWindow, used on the main thread right after it was built;
        // every selector below is public AppKit / Core Animation API with the argument types given.
        unsafe {
            // NSStatusWindowLevel: above ordinary floating windows
            let _: () = msg_send![ns, setLevel: 25isize];
            // canJoinAllSpaces | stationary | ignoresCycle | fullScreenAuxiliary
            let behaviour: usize = (1 << 0) | (1 << 4) | (1 << 6) | (1 << 8);
            let _: () = msg_send![ns, setCollectionBehavior: behaviour];
            let _: () = msg_send![ns, setHidesOnDeactivate: Bool::NO];
            let _: () = msg_send![ns, setOpaque: Bool::NO];
            if let Some(cls) = AnyClass::get(c"NSColor") {
                let clear: *mut AnyObject = msg_send![cls, clearColor];
                let _: () = msg_send![ns, setBackgroundColor: clear];
            }
            let view: *mut AnyObject = msg_send![ns, contentView];
            if !view.is_null() {
                let _: () = msg_send![view, setWantsLayer: Bool::YES];
                let layer: *mut AnyObject = msg_send![view, layer];
                if !layer.is_null() {
                    let _: () = msg_send![layer, setCornerRadius: 22.0f64];
                    let _: () = msg_send![layer, setMasksToBounds: Bool::YES];
                }
            }
        }
    });
}

// ── commands (app commands: not ACL-checked, like every cg_rec_* command) ─────────────────────

/// Show (true) or hide (false) the bar of the recording now on; also what the setting switch calls.
#[tauri::command]
pub fn cg_rec_bar(app: AppHandle, show: bool) {
    if show {
        {
            let mut st = lock(state());
            st.wanted = true;
            st.hidden = false;
        }
        if matches!(app.state::<super::Recorder>().phase(), Phase::Recording | Phase::Paused) {
            open(&app);
        }
    } else {
        lock(state()).wanted = false;
        close(&app);
    }
}

/// A mouse-down on the bar's body: let macOS drag the window (the page cannot move windows itself).
#[tauri::command]
pub fn cg_rec_bar_drag(window: tauri::WebviewWindow) {
    if window.label() == BAR_WINDOW {
        let _ = window.start_dragging();
    }
}

/// The bar's "⋯": a native menu at the pointer (it needs no room in the 44-point window).
#[tauri::command]
pub fn cg_rec_bar_menu(app: AppHandle, window: tauri::WebviewWindow) -> Result<(), String> {
    use tauri::menu::{Menu, MenuItem};
    if window.label() != BAR_WINDOW {
        return Err("not the bar".into());
    }
    let st = super::status_of(&app.state::<super::Recorder>());
    let items = menu_items(
        st.mic.as_ref().map(|m| m.muted).unwrap_or(false),
        st.mic.as_ref().and_then(|m| m.device.as_deref()),
        st.system.as_ref().and_then(|m| m.device.as_deref()),
    );
    let built: Vec<MenuItem<tauri::Wry>> = items
        .iter()
        .map(|(id, label, on)| MenuItem::with_id(&app, *id, label, *on, None::<&str>))
        .collect::<tauri::Result<_>>()
        .map_err(|e| e.to_string())?;
    let refs: Vec<&dyn tauri::menu::IsMenuItem<tauri::Wry>> = built.iter().map(|m| m as &dyn tauri::menu::IsMenuItem<tauri::Wry>).collect();
    let menu = Menu::with_items(&app, &refs).map_err(|e| e.to_string())?;
    window.popup_menu(&menu).map_err(|e| e.to_string())
}

/// "Open" after a recording was saved (and "Open CanonGraph"): the main window, on Calls.
#[tauri::command]
pub fn cg_rec_bar_open(app: AppHandle) {
    open_main(&app);
    use tauri::Emitter;
    let _ = app.emit("rec://show-calls", ());
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(name: &str, x: f64, y: f64, w: f64, h: f64) -> Display {
        Display { key: display_key(Some(name), w, h), x, y, w, h }
    }

    #[test]
    fn the_first_time_the_bar_is_at_the_top_centre_of_the_main_display() {
        let main = d("Built-in", 0.0, 0.0, 1440.0, 900.0);
        let (x, y) = choose(&BarMemory::default(), &[main.clone()], &main);
        assert_eq!(x, (1440.0 - W) / 2.0);
        assert!(y > 0.0 && y < 80.0);
    }

    #[test]
    fn it_returns_to_where_it_was_left_on_each_display() {
        let main = d("Built-in", 0.0, 0.0, 1440.0, 900.0);
        let ext = d("Studio", 1440.0, 0.0, 2560.0, 1440.0);
        let all = [main.clone(), ext.clone()];
        let mut mem = BarMemory::default();
        remember(&mut mem, &all, 2000.0, 300.0);          // dragged onto the external display
        assert_eq!(mem.last.as_deref(), Some(ext.key.as_str()));
        assert_eq!(choose(&mem, &all, &main), (2000.0, 300.0));
        remember(&mut mem, &all, 100.0, 50.0);            // then onto the main one
        assert_eq!(choose(&mem, &all, &main), (100.0, 50.0));
        // the external display's own spot is kept for the next time it is the last one
        assert_eq!(mem.spots[&ext.key], (560.0, 300.0));
    }

    #[test]
    fn a_display_that_is_gone_puts_it_at_the_top_centre_of_the_main_one() {
        let main = d("Built-in", 0.0, 0.0, 1440.0, 900.0);
        let ext = d("Studio", 1440.0, 0.0, 2560.0, 1440.0);
        let mut mem = BarMemory::default();
        remember(&mut mem, &[main.clone(), ext], 2000.0, 300.0);
        assert_eq!(choose(&mem, &[main.clone()], &main), top_centre(&main));
    }

    #[test]
    fn a_smaller_display_keeps_the_bar_on_screen() {
        let big = d("Same", 0.0, 0.0, 2560.0, 1440.0);
        let mut mem = BarMemory::default();
        remember(&mut mem, &[big.clone()], 2400.0, 1400.0);
        // the same display name now reports a smaller size: a different key, so the top centre
        let small = d("Same", 0.0, 0.0, 1280.0, 800.0);
        assert_eq!(choose(&mem, &[small.clone()], &small), top_centre(&small));
        // and a spot that would fall off the same display is pulled back inside
        let mut mem2 = BarMemory::default();
        mem2.last = Some(small.key.clone());
        mem2.spots.insert(small.key.clone(), (5000.0, 5000.0));
        assert_eq!(choose(&mem2, &[small.clone()], &small), (1280.0 - W, 800.0 - H));
    }

    #[test]
    fn a_bar_between_displays_is_filed_under_the_display_holding_its_middle() {
        let a = d("A", 0.0, 0.0, 1000.0, 800.0);
        let b = d("B", 1000.0, 0.0, 1000.0, 800.0);
        let mut mem = BarMemory::default();
        remember(&mut mem, &[a.clone(), b.clone()], 900.0, 10.0);   // middle at 1030: display B
        assert_eq!(mem.last.as_deref(), Some(b.key.as_str()));
        remember(&mut mem, &[a, b], 5000.0, 10.0);                  // off every display: unchanged
        assert!(mem.last.is_some());
    }

    #[test]
    fn the_memory_file_is_read_tolerantly() {
        assert_eq!(parse(""), BarMemory::default());
        assert_eq!(parse("not json"), BarMemory::default());
        let m = BarMemory { last: Some("A@1x1".into()), spots: [("A@1x1".to_string(), (3.0, 4.0))].into() };
        assert_eq!(parse(&serde_json::to_string(&m).unwrap()), m);
    }

    #[test]
    fn the_menu_says_what_is_recorded_and_what_the_mute_will_do() {
        let m = menu_items(false, Some("MacBook Pro Microphone"), Some("All sound this Mac plays"));
        assert_eq!(m[0].1, "Mute my side");
        assert!(m.iter().any(|i| i.1 == "Input: MacBook Pro Microphone" && !i.2));
        assert!(m.iter().any(|i| i.1 == "Output: All sound this Mac plays" && !i.2));
        assert!(m.iter().any(|i| i.1 == "Open CanonGraph" && i.2));
        assert!(m.iter().any(|i| i.1 == "Hide this bar" && i.2));
        assert_eq!(menu_items(true, None, None)[0].1, "Unmute my side");
        assert_eq!(menu_items(true, None, None)[2].1, "Input: none");
    }

    #[test]
    fn the_bar_window_is_not_the_main_window() {
        // main.rs ends the app only when the window labelled "main" is destroyed
        assert_ne!(BAR_WINDOW, "main");
        assert_eq!((W, H), (260.0, 44.0));
    }
}
