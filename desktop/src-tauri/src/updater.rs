// In-app updates (2.1 distribution): check a feed, verify the minisign signature, install, restart.
//
// THE FEED. A GitHub Release in the PUBLIC releases repository (the update feed reads only the release
// assets and `latest.json`) serves
//
//     https://github.com/<owner>/<repo>/releases/latest/download/latest.json
//
// `<owner>/<repo>` is fixed AT BUILD TIME: `CG_RELEASES_REPO=owner/repo ./desktop/build.sh`
// (default `DEFAULT_RELEASES_REPO`, a placeholder documented in docs/RELEASING.md), or a whole URL
// with `CG_UPDATE_FEED_URL`. `scripts/make_release.py` writes the matching `latest.json`.
//
// TRUST. Every artifact is verified against the minisign PUBLIC key in tauri.conf.json
// (`plugins.updater.pubkey`) before a byte of it is installed — the plugin does that inside
// `Update::download`, and the tests below prove a tampered archive is refused. The private key
// never enters the repo (docs/RELEASING.md, "Updater key custody").
//
// A RUNTIME override, `CG_UPDATE_FEED` in the app's environment, exists for the owner's manual
// install test against a staging feed. RELEASE BUILDS ACCEPT HTTPS ONLY — from the override and
// from anywhere else: `plugins.updater.dangerousInsecureTransportProtocol` is false in
// tauri.conf.json (the release gate's package stage checks it) and `validate_feed` refuses plain
// http unless this is a debug/test build, where a LOOPBACK http feed is allowed so the tests can
// serve one. The signature check is the same either way: a feed can only ever install something
// the release key signed. The plugin's JS commands are not granted to the webview, so the page
// cannot point the updater anywhere.

use std::sync::Mutex;
use tauri_plugin_updater::{Update, UpdaterExt};
use url::Url;

/// The repository whose Releases hold the update feed. A fork sets its own with CG_RELEASES_REPO.
pub(crate) const DEFAULT_RELEASES_REPO: &str = "jvattimo1/canongraph";

/// The feed this build checks, baked in at compile time.
pub(crate) fn compiled_feed() -> String {
    if let Some(u) = option_env!("CG_UPDATE_FEED_URL") {
        if !u.is_empty() {
            return u.to_string();
        }
    }
    let repo = option_env!("CG_RELEASES_REPO").filter(|r| !r.is_empty()).unwrap_or(DEFAULT_RELEASES_REPO);
    feed_for_repo(repo)
}

pub(crate) fn feed_for_repo(repo: &str) -> String {
    format!("https://github.com/{repo}/releases/latest/download/latest.json")
}

/// Validate a feed URL: https anywhere; plain http ONLY in a debug/test build and only to loopback.
pub(crate) fn validate_feed(raw: &str) -> Result<Url, String> {
    validate_feed_for(raw, cfg!(debug_assertions))
}

pub(crate) fn validate_feed_for(raw: &str, allow_loopback_http: bool) -> Result<Url, String> {
    let url = Url::parse(raw).map_err(|e| format!("invalid update feed {raw:?}: {e}"))?;
    match url.scheme() {
        "https" => Ok(url),
        "http" if !allow_loopback_http => {
            Err(format!("refusing plain-http update feed {raw:?}: release builds accept https only"))
        }
        "http" => match url.host_str() {
            Some("127.0.0.1") | Some("localhost") | Some("[::1]") => Ok(url),
            _ => Err(format!("refusing plain-http update feed {raw:?}: only loopback may skip TLS")),
        },
        other => Err(format!("refusing update feed scheme {other:?}")),
    }
}

/// The feed(s) to check: the runtime override when set (validated), else the compiled one.
pub(crate) fn feed_urls(runtime_override: Option<String>) -> Result<Vec<Url>, String> {
    let raw = runtime_override.filter(|s| !s.trim().is_empty()).unwrap_or_else(compiled_feed);
    Ok(vec![validate_feed(raw.trim())?])
}

/// What the UI shows.
#[derive(Debug, Clone, serde::Serialize, PartialEq)]
pub(crate) struct UpdateStatus {
    pub(crate) current: String,
    pub(crate) available: bool,
    pub(crate) version: Option<String>,
    pub(crate) notes: Option<String>,
    pub(crate) date: Option<String>,
    pub(crate) feed: String,
}

/// The update found by the last check, kept for "Install and restart".
#[derive(Default)]
pub(crate) struct PendingUpdate(pub(crate) Mutex<Option<Update>>);

/// Check `endpoints` for a newer release. Pure plumbing over the plugin, shared by the command and
/// the tests (which point it at a local feed).
pub(crate) async fn check_with<R: tauri::Runtime>(
    app: &tauri::AppHandle<R>,
    endpoints: Vec<Url>,
    executable: Option<std::path::PathBuf>,
) -> Result<(UpdateStatus, Option<Update>), String> {
    let feed = endpoints.first().map(|u| u.to_string()).unwrap_or_default();
    let mut builder = app
        .updater_builder()
        .endpoints(endpoints)
        .map_err(|e| format!("update feed rejected: {e}"))?
        .timeout(std::time::Duration::from_secs(30));
    if let Some(exe) = executable {
        builder = builder.executable_path(exe);
    }
    let updater = builder.build().map_err(|e| format!("updater unavailable: {e}"))?;
    let current = app.package_info().version.to_string();
    match updater.check().await {
        Ok(Some(u)) => Ok((
            UpdateStatus {
                current,
                available: true,
                version: Some(u.version.clone()),
                notes: u.body.clone(),
                date: u.date.map(|d| d.to_string()),
                feed,
            },
            Some(u),
        )),
        Ok(None) => Ok((
            UpdateStatus { current, available: false, version: None, notes: None, date: None, feed },
            None,
        )),
        Err(e) => Err(format!("could not check for updates: {e}")),
    }
}

#[tauri::command]
pub(crate) async fn cg_update_check(
    app: tauri::AppHandle,
    pending: tauri::State<'_, PendingUpdate>,
) -> Result<UpdateStatus, String> {
    let endpoints = feed_urls(std::env::var("CG_UPDATE_FEED").ok())?;
    let (status, update) = check_with(&app, endpoints, None).await?;
    *crate::lock(&pending.0) = update;
    Ok(status)
}

/// An update may be installed only while no call is being recorded (the install stops the app).
/// Pure, so it is tested without the updater plugin.
pub(crate) fn install_gate(phase: crate::recorder::machine::Phase) -> Result<(), String> {
    use crate::recorder::machine::Phase;
    match phase {
        Phase::Idle => Ok(()),
        Phase::Recording | Phase::Paused | Phase::Stopping => {
            Err("Stop the recording first, then install the update.".to_string())
        }
    }
}

/// After an install attempt: a failed one puts the update back into `pending` so the next click
/// retries. A successful one leaves it spent. Generic so it is tested without the plugin.
pub(crate) fn put_back_on_failure<T>(slot: &std::sync::Mutex<Option<T>>, item: T, installed: bool) {
    if !installed {
        // never over a newer result from a check that ran during the download
        let mut s = crate::lock(slot);
        if s.is_none() {
            *s = Some(item);
        }
    }
}

/// Download (signature verified by the plugin), install over this bundle, stop our children,
/// restart. Returns only on failure — success ends in `app.restart()`.
#[tauri::command]
pub(crate) async fn cg_update_install(
    app: tauri::AppHandle,
    pending: tauri::State<'_, PendingUpdate>,
) -> Result<(), String> {
    // Refuse BEFORE downloading or replacing anything while a call is being recorded.
    install_gate(crate::recorder::current_phase(&app))?;
    let update = crate::lock(&pending.0)
        .take()
        .ok_or_else(|| "no update is pending — check for updates first".to_string())?;
    if let Err(e) = update.download_and_install(|_, _| {}, || {}).await {
        // put it back so the next click retries instead of asking for a new check
        put_back_on_failure(&pending.0, update, false);
        return Err(format!("the update could not be installed: {e}"));
    }
    // A recording may have started during the download (shortcut, offer, bar): never cut it off.
    // The new version is on disk and is what opens next time.
    if install_gate(crate::recorder::current_phase(&app)).is_err() {
        return Err(
            "The update is installed. It will be used the next time you open CanonGraph, because a recording is running now."
                .to_string(),
        );
    }
    crate::shutdown_children(&app);
    app.restart();
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::sync::Arc;

    // A throwaway minisign keypair made for these tests with `cargo tauri signer generate`; its
    // private key was discarded. fixtures/updater/payload.tar.gz.sig is its signature over
    // payload.tar.gz. NOT the release key — that one never enters the repo.
    const TEST_PUBKEY: &str = include_str!("../tests/fixtures/updater/test.key.pub");
    const PAYLOAD: &[u8] = include_bytes!("../tests/fixtures/updater/payload.tar.gz");
    const PAYLOAD_SIG: &str = include_str!("../tests/fixtures/updater/payload.tar.gz.sig");

    #[test]
    fn the_feed_is_the_releases_repo_and_only_tls_or_loopback() {
        assert_eq!(
            feed_for_repo("acme/releases"),
            "https://github.com/acme/releases/releases/latest/download/latest.json"
        );
        assert!(compiled_feed().starts_with("https://"));
        assert!(validate_feed("https://example.com/latest.json").is_ok());
        assert!(validate_feed("http://127.0.0.1:8765/latest.json").is_ok());
        assert!(validate_feed("http://localhost/latest.json").is_ok());
        assert!(validate_feed("http://evil.example/latest.json").is_err());
        assert!(validate_feed("file:///tmp/latest.json").is_err());
        // a RELEASE build refuses every plain-http feed, loopback included
        assert!(validate_feed_for("http://127.0.0.1:8765/latest.json", false).is_err());
        assert!(validate_feed_for("https://example.com/latest.json", false).is_ok());
        assert_eq!(feed_urls(None).unwrap()[0].as_str(), compiled_feed());
        assert_eq!(
            feed_urls(Some("http://127.0.0.1:1/x.json".into())).unwrap()[0].as_str(),
            "http://127.0.0.1:1/x.json"
        );
    }

    #[test]
    fn the_shipped_config_carries_a_pubkey_and_the_releases_feed() {
        let conf: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let up = &conf["plugins"]["updater"];
        let key = up["pubkey"].as_str().unwrap();
        assert!(key.len() > 40 && !key.contains("PRIVATE"), "a public key, never a private one");
        assert!(up["endpoints"][0].as_str().unwrap().ends_with("/releases/latest/download/latest.json"));
        assert!(up["endpoints"][0].as_str().unwrap().starts_with("https://"));
        assert_eq!(
            up["dangerousInsecureTransportProtocol"].as_bool().unwrap_or(false),
            false,
            "the SHIPPED config must refuse non-https feeds (tests use their own mock config)"
        );
    }

    /// A tiny HTTP server: `/latest.json` → the manifest, `/good.tar.gz` → the signed payload,
    /// `/bad.tar.gz` → the payload with one byte flipped.
    fn serve(manifest: impl Fn(u16) -> String + Send + Sync + 'static) -> u16 {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let manifest = Arc::new(manifest);
        std::thread::spawn(move || {
            for s in l.incoming() {
                let Ok(mut s) = s else { continue };
                let manifest = manifest.clone();
                std::thread::spawn(move || {
                    let mut buf = [0u8; 4096];
                    let n = s.read(&mut buf).unwrap_or(0);
                    let req = String::from_utf8_lossy(&buf[..n]).to_string();
                    let path = req.split_whitespace().nth(1).unwrap_or("/").to_string();
                    let (ctype, body): (&str, Vec<u8>) = match path.as_str() {
                        "/latest.json" => ("application/json", manifest(port).into_bytes()),
                        "/good.tar.gz" => ("application/octet-stream", PAYLOAD.to_vec()),
                        "/bad.tar.gz" => {
                            let mut b = PAYLOAD.to_vec();
                            let last = b.len() - 1;
                            b[last] ^= 0xff;
                            ("application/octet-stream", b)
                        }
                        _ => ("text/plain", b"nope".to_vec()),
                    };
                    let status = if body == b"nope" { "404 Not Found" } else { "200 OK" };
                    let _ = write!(
                        s,
                        "HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        body.len()
                    );
                    let _ = s.write_all(&body);
                });
            }
        });
        port
    }

    fn manifest(version: &str, file: &str) -> impl Fn(u16) -> String + Send + Sync + 'static {
        let (version, file) = (version.to_string(), file.to_string());
        move |port| {
            serde_json::json!({
                "version": version,
                "notes": "Faster answers.",
                "pub_date": "2026-09-27T12:00:00Z",
                "platforms": {
                    "darwin-aarch64": {"url": format!("http://127.0.0.1:{port}/{file}"), "signature": PAYLOAD_SIG.trim()},
                    "darwin-x86_64": {"url": format!("http://127.0.0.1:{port}/{file}"), "signature": PAYLOAD_SIG.trim()}
                }
            })
            .to_string()
        }
    }

    fn app() -> tauri::App<tauri::test::MockRuntime> {
        let mut ctx = tauri::test::mock_context(tauri::test::noop_assets());
        ctx.package_info_mut().version = "2.1.0".parse().unwrap();
        ctx.config_mut().plugins.0.insert(
            "updater".into(),
            serde_json::json!({"pubkey": TEST_PUBKEY.trim(), "endpoints": [], "dangerousInsecureTransportProtocol": true}),
        );
        tauri::test::mock_builder()
            .plugin(tauri_plugin_updater::Builder::new().build())
            .build(ctx)
            .expect("mock app")
    }

    fn fake_exe() -> Option<std::path::PathBuf> {
        Some("/tmp/cg-updater-test/CanonGraph.app/Contents/MacOS/canongraph-desktop".into())
    }

    fn run<F: std::future::Future>(f: F) -> F::Output {
        tauri::async_runtime::block_on(f)
    }

    #[test]
    fn a_newer_release_is_detected_and_its_signature_verifies() {
        let a = app();
        let port = serve(manifest("2.2.0", "good.tar.gz"));
        let feed = validate_feed(&format!("http://127.0.0.1:{port}/latest.json")).unwrap();
        let (st, up) = run(check_with(a.handle(), vec![feed], fake_exe())).unwrap();
        assert!(st.available, "{st:?}");
        assert_eq!(st.current, "2.1.0");
        assert_eq!(st.version.as_deref(), Some("2.2.0"));
        assert_eq!(st.notes.as_deref(), Some("Faster answers."));
        let bytes = run(up.unwrap().download(|_, _| {}, || {})).expect("signature must verify");
        assert_eq!(bytes, PAYLOAD);
    }

    #[test]
    fn a_tampered_archive_is_refused() {
        let a = app();
        let port = serve(manifest("2.2.0", "bad.tar.gz"));
        let feed = validate_feed(&format!("http://127.0.0.1:{port}/latest.json")).unwrap();
        let (_, up) = run(check_with(a.handle(), vec![feed], fake_exe())).unwrap();
        let err = run(up.unwrap().download(|_, _| {}, || {})).expect_err("a flipped byte must not verify");
        assert!(err.to_string().to_lowercase().contains("signature"), "{err}");
    }

    #[test]
    fn the_same_or_an_older_version_is_not_an_update() {
        let a = app();
        for v in ["2.1.0", "2.0.9"] {
            let port = serve(manifest(v, "good.tar.gz"));
            let feed = validate_feed(&format!("http://127.0.0.1:{port}/latest.json")).unwrap();
            let (st, up) = run(check_with(a.handle(), vec![feed], fake_exe())).unwrap();
            assert!(!st.available && up.is_none(), "{v}: {st:?}");
        }
    }

    #[test]
    fn an_unreachable_feed_is_an_error_not_a_crash() {
        let a = app();
        let feed = validate_feed("http://127.0.0.1:9/latest.json").unwrap();
        assert!(run(check_with(a.handle(), vec![feed], fake_exe())).is_err());
    }
}

#[cfg(test)]
mod s9a_tests {
    use super::*;
    use crate::recorder::machine::Phase;
    use std::sync::Mutex;

    #[test]
    fn s9a_an_update_waits_for_a_recording_to_end() {
        assert!(install_gate(Phase::Idle).is_ok());
        for p in [Phase::Recording, Phase::Paused, Phase::Stopping] {
            assert_eq!(install_gate(p).unwrap_err(), "Stop the recording first, then install the update.");
        }
    }

    #[test]
    fn s9a_a_failed_install_puts_the_update_back() {
        let slot: Mutex<Option<u8>> = Mutex::new(None);
        put_back_on_failure(&slot, 7, false);
        assert_eq!(*slot.lock().unwrap(), Some(7));
        // a newer pending result is not overwritten
        let newer: Mutex<Option<u8>> = Mutex::new(Some(9));
        put_back_on_failure(&newer, 7, false);
        assert_eq!(*newer.lock().unwrap(), Some(9));
        let spent: Mutex<Option<u8>> = Mutex::new(None);
        put_back_on_failure(&spent, 7, true);
        assert_eq!(*spent.lock().unwrap(), None);
    }
}
