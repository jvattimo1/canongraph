// The webview's only door to the engine: `cg_call`, the URL normalisation + validation that is the
// app's entire privilege boundary, and the shared HTTP client with its timeouts.

use super::*;

/// Deadline for an ordinary engine call.
///
/// `reqwest::Client::new()` has NO default timeout, and that is not a theoretical gap here: the
/// engine can block for a long time inside a single request (the Kùzu writer lock wait, an embed,
/// a wedged extractor). Without a deadline the `send()` future never resolves, the `invoke`
/// promise never settles, and every UI state machine in this app renders "Loading…" with no
/// timeout and no cancel (the retired desktop/ui screens all did). The user's only
/// signal is that nothing ever happens — which is indistinguishable from the app being broken.
///
/// 60s is chosen to be far longer than any read path the UI actually has (search, documents,
/// viewdata, proposals are all sub-second on a warm engine) while still being a length a human
/// will sit through before deciding something is wrong.
pub(crate) const HTTP_REQUEST_TIMEOUT: Duration = Duration::from_secs(60);

/// Deadline for the ingest family — the ONE class of call whose honest duration is minutes.
///
/// Applying `HTTP_REQUEST_TIMEOUT` to an ingest would be a NEW bug, not a fix: a 400-page PDF is
/// extraction plus chunking plus an embed pass per chunk, and cancelling that at 60s would report
/// a healthy import as a failure. It is still bounded rather than absent, because "forever" is
/// the defect being fixed — an engine wedged inside an ingest must eventually surface as an
/// error the user can act on rather than a spinner with no end.
pub(crate) const HTTP_INGEST_TIMEOUT: Duration = Duration::from_secs(30 * 60);

/// Deadline for the few read routes whose measured worst case is minutes, not milliseconds
/// (tables, changes, imports, memory_status, recall_check, overview). Bounded, not absent.
pub(crate) const HTTP_SLOW_READ_TIMEOUT: Duration = Duration::from_secs(10 * 60);

/// Deadline for establishing the TCP connection itself.
///
/// Separate from the request timeout on purpose. The peer is a loopback port we spawned; a
/// connect that takes longer than a blink means nothing is listening yet (the sidecar is still
/// booting) or something is wedged at the socket layer. Failing fast here is what makes the boot
/// probe's retry loop work as a retry loop instead of a single long stall.
pub(crate) const HTTP_CONNECT_TIMEOUT: Duration = Duration::from_secs(5);

/// The process-wide HTTP client, built exactly once.
///
/// It used to be `reqwest::Client::new()` INSIDE `cg_call`, i.e. once per request. Each `Client`
/// owns a connection pool that was then dropped immediately, so nothing was ever kept alive and
/// every call paid a fresh TCP handshake. Library runs 4 imports concurrently and Review drains 3
/// evidence-quote fetches concurrently, so this was real churn, not a micro-optimisation.
///
/// `Result` rather than a silent fallback: `build()` can fail, and an `unwrap_or_else(Client::new)`
/// would quietly hand back exactly the untimed client this constant exists to eliminate.
pub(crate) static HTTP_CLIENT: OnceLock<Result<reqwest::Client, String>> = OnceLock::new();

/// One builder, one place. Parameterised so the timeout behaviour can be tested against a real
/// socket without waiting `HTTP_REQUEST_TIMEOUT` to find out.
pub(crate) fn build_http_client(request: Duration, connect: Duration) -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .timeout(request)
        .connect_timeout(connect)
        // Loopback only, one peer. A pool larger than the app's own concurrency (4 imports + 3
        // quote fetches) buys nothing, and idle sockets to a process we may restart are a
        // liability rather than an asset.
        .pool_max_idle_per_host(8)
        .pool_idle_timeout(Duration::from_secs(90))
        .build()
        .map_err(|e| format!("could not build the HTTP client: {e}"))
}

pub(crate) fn http_client() -> Result<&'static reqwest::Client, String> {
    HTTP_CLIENT
        .get_or_init(|| build_http_client(HTTP_REQUEST_TIMEOUT, HTTP_CONNECT_TIMEOUT))
        .as_ref()
        .map_err(|e| e.clone())
}

/// How long this particular call is allowed to take.
///
/// Deliberately narrow: only the ingest family gets the long deadline. Everything else the UI
/// calls is the engine answering from data it already holds, so a minute of silence on one of
/// those means wedged, not busy — and reporting that is the entire point of the timeout.
///
/// Takes the NORMALIZED path (`Url::path()`, post-`resolve_api_url`), so no spelling of a path
/// can pick a different deadline than the one that matches the endpoint actually being called.
pub(crate) fn request_timeout(path: &str) -> Duration {
    let Some(rest) = path.strip_prefix("/api/v1/") else {
        return HTTP_REQUEST_TIMEOUT;
    };
    // First segment only. `ingest_file` is the per-file import route (an engine without the cg29
    // import queue, whose `/imports` POST returns at once and needs no long deadline); `ingest`
    // and `ingest_document` are the other two long-running routes the engine exposes (server.py's
    // REST table) and are listed so wiring one up later does not silently inherit a 60s cap.
    let endpoint = rest.split(['/', '?']).next().unwrap_or("");
    match endpoint {
        "ingest" | "ingest_file" | "ingest_document" => HTTP_INGEST_TIMEOUT,
        // Measured worst cases of minutes (tables 434 s, changes 153 s, imports 119 s, ...).
        "tables" | "changes" | "imports" | "memory_status" | "recall_check" | "overview" => {
            HTTP_SLOW_READ_TIMEOUT
        }
        _ => HTTP_REQUEST_TIMEOUT,
    }
}

/// The loopback origin our sidecar listens on. Every caller-supplied path is resolved against
/// this and must still land on it afterwards.
pub(crate) fn sidecar_base(port: u16) -> Url {
    Url::parse(&format!("http://127.0.0.1:{port}/")).expect("loopback base is always a valid URL")
}

/// Turn a caller-supplied `path` into the exact URL `cg_call` will request — or refuse it.
///
/// THIS IS THE APPLICATION'S ENTIRE PRIVILEGE BOUNDARY. The desktop sets neither `CG_READ_ONLY`
/// nor `CANONGRAPH_LOCK_MEMORIES`, and `CG_AUTH_TOKEN` grants role `admin`, so every memory-admin
/// verb — `delete_profile` included — is live behind the sidecar's other endpoints. Nothing else
/// stands between the webview and them.
///
/// The previous version checked `path.starts_with("/api/v1/")` on the RAW string and then pasted
/// it into a `format!`. That validated a different string than the one that was requested: the URL
/// parser inside `reqwest` resolves `..` (and its percent-encoded spellings) afterwards, so
/// `/api/v1/../../mcp` passed the check and arrived at the MCP endpoint with the admin token
/// attached. The fix is not a better string check — it is to build the URL FIRST, let
/// normalization happen, and then validate the result. What we check is now what we send.
pub(crate) fn resolve_api_url(port: u16, path: &str) -> Result<Url, String> {
    // One error shape for every refusal. The UI prints this verbatim, and a caller who is
    // fishing for the boundary learns nothing from which clause tripped.
    let refuse = || format!("refusing to call {path:?}: only /api/v1/ paths are allowed");

    // Callers may supply a PATH and nothing more. A leading "//" is a protocol-relative URL
    // (`//evil.example/x`) and anything with a scheme is absolute; either would move the request
    // to another origin. Rejecting both syntactically means the parse below is never handed an
    // authority to honor in the first place.
    if !path.starts_with('/') || path.starts_with("//") {
        return Err(refuse());
    }

    let url = sidecar_base(port).join(path).map_err(|_| refuse())?;

    // Re-check the URL we are actually about to request. `join` has already collapsed "." and
    // ".." segments, so a traversal surfaces here as a normalized path that simply no longer
    // starts with /api/v1/. Origin is pinned too: a userinfo prefix (`user@evil/`) or an https
    // scheme would each be a different destination than the one we spawned.
    if url.scheme() != "http"
        || url.host_str() != Some("127.0.0.1")
        || url.port_or_known_default() != Some(port)
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return Err(refuse());
    }
    if !url.path().starts_with("/api/v1/") {
        return Err(refuse());
    }

    // Assert the normalization outcome rather than trusting it. If some future `url` release
    // stops collapsing a traversal spelling — `%2e%2e`, a stray literal ".." — we refuse instead
    // of silently forwarding it. Legitimate paths never contain either: the UI percent-encodes
    // ids, and percent-encoding leaves "." alone.
    let path_only = url.path();
    if path_only.to_ascii_lowercase().contains("%2e")
        || path_only.split('/').any(|seg| seg == ".." || seg == ".")
    {
        return Err(refuse());
    }

    Ok(url)
}

/// The routes the page may call, one `METHOD /api/v1/path` per line. SINGLE SOURCE OF TRUTH: the
/// same file is read by `desktop/app/tests/route-allowlist.test.ts` (the page names no route that
/// is missing here, and none that is superfluous) and `tests/test_proxy_allowlist.py` (the engine
/// serves every route here). See the header of the file for the format.
pub(crate) const ALLOWED_ROUTES: &str = include_str!("../allowed_routes.txt");

#[derive(Debug, PartialEq)]
enum Seg {
    /// A fixed segment: matched byte for byte.
    Lit(String),
    /// `{name}`: exactly one segment, an id or a name, never a separator or a dot segment.
    Param,
}

/// When a route needs the person's native confirmation (the `!` tag in allowed_routes.txt).
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum Gate {
    /// `!`: every call.
    Always,
    /// `!if:field`: only a call whose JSON body has `field: true` (the engine's own test for
    /// "this one really does it"; without it the route only previews).
    WhenBodyTrue(String),
}

#[derive(Debug)]
pub(crate) struct Rule {
    method: String,
    segs: Vec<Seg>,
    /// `METHOD path` exactly as written in the list: the key of the dialog sentence (confirm.rs).
    pub(crate) pattern: String,
    pub(crate) gate: Option<Gate>,
}

#[derive(Debug)]
pub(crate) struct RouteTable {
    pub(crate) rules: Vec<Rule>,
    /// Lines that were not understood. They grant nothing (fail closed) and a test requires none.
    pub(crate) malformed: Vec<String>,
}

impl RouteTable {
    pub(crate) fn parse(text: &str) -> RouteTable {
        let mut rules = Vec::new();
        let mut malformed = Vec::new();
        for raw in text.lines() {
            let line = raw.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let mut parts = line.split_whitespace();
            let (Some(method), Some(path), tag, None) =
                (parts.next(), parts.next(), parts.next(), parts.next())
            else {
                malformed.push(line.to_string());
                continue;
            };
            let gate = match tag {
                None => None,
                Some("!") => Some(Gate::Always),
                Some(t) => match t.strip_prefix("!if:") {
                    Some(f) if !f.is_empty() && f.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') => {
                        Some(Gate::WhenBodyTrue(f.to_string()))
                    }
                    _ => {
                        malformed.push(line.to_string());
                        continue;
                    }
                },
            };
            let body = path.strip_prefix('/');
            let valid = matches!(method, "GET" | "POST")
                && body.is_some()
                && !path.ends_with('/')
                && !path.contains(['?', '#', '%', '\\']);
            if !valid {
                malformed.push(line.to_string());
                continue;
            }
            let segs: Vec<Seg> = body
                .unwrap_or("")
                .split('/')
                .map(|s| {
                    if s.starts_with('{') && s.ends_with('}') && s.len() > 2 {
                        Seg::Param
                    } else {
                        Seg::Lit(s.to_string())
                    }
                })
                .collect();
            let bad_seg = segs.iter().any(|s| match s {
                Seg::Lit(l) => l.is_empty() || l == "." || l == ".." || l.contains(['{', '}']),
                Seg::Param => false,
            });
            if bad_seg || segs.first() != Some(&Seg::Lit("api".into())) {
                malformed.push(line.to_string());
                continue;
            }
            rules.push(Rule { method: method.to_string(), segs, pattern: format!("{method} {path}"), gate });
        }
        RouteTable { rules, malformed }
    }
}

fn route_table() -> &'static RouteTable {
    static TABLE: OnceLock<RouteTable> = OnceLock::new();
    TABLE.get_or_init(|| {
        let t = RouteTable::parse(ALLOWED_ROUTES);
        // Unreachable in a shipped build (a test requires none), and harmless if it happens: a
        // line that is not understood grants nothing.
        for line in &t.malformed {
            eprintln!("allowed_routes.txt: ignoring malformed line {line:?}");
        }
        t
    })
}

/// A path-parameter segment is acceptable only if it names one thing: not empty, not a dot
/// segment, and carrying no spelling of a separator (`/`, `\`), a dot, or NUL, literal or
/// percent-encoded, that something downstream might decode into a different route.
fn param_ok(seg: &str) -> bool {
    if seg.is_empty() || seg == "." || seg == ".." {
        return false;
    }
    let lower = seg.to_ascii_lowercase();
    !(lower.contains("%2f") || lower.contains("%5c") || lower.contains("%2e") || lower.contains("%00")
        || seg.contains(['\\', '/']) || seg.chars().any(|c| c.is_control()))
}

/// The rule that matches `method` on `path` (the NORMALIZED URL path, no query), if any.
pub(crate) fn find_rule<'a>(table: &'a RouteTable, method: &str, path: &str) -> Option<&'a Rule> {
    let body = path.strip_prefix('/')?;
    let segs: Vec<&str> = body.split('/').collect();
    table.rules.iter().find(|r| {
        r.method == method
            && r.segs.len() == segs.len()
            && r.segs.iter().zip(&segs).all(|(want, got)| match want {
                Seg::Lit(l) => l == got,
                Seg::Param => param_ok(got),
            })
    })
}

/// Whether the page may call `method` on `path`. `path` is the NORMALIZED URL path (no query).
pub(crate) fn route_allowed(method: &str, path: &str) -> bool {
    find_rule(route_table(), method, path).is_some()
}

/// The HTTP method of a `cg_call`: the page sends no `method`; a body means POST, none means GET.
pub(crate) fn method_for(has_body: bool) -> &'static str {
    if has_body {
        "POST"
    } else {
        "GET"
    }
}

/// Everything `cg_call` checks before it touches the network: the URL boundary
/// (`resolve_api_url`) AND the allow-list (`route_allowed`). Pure, so a refusal can never be a
/// network call. Returns the exact URL to request.
pub(crate) fn authorize(port: u16, method: &str, path: &str) -> Result<Url, String> {
    let url = resolve_api_url(port, path)?;
    if !route_allowed(method, url.path()) {
        // One shape, and it does not echo the table: a caller probing for the boundary learns
        // only that this method + path is not something the app does.
        return Err(format!("refusing {method} {path:?}: not a route the app uses"));
    }
    Ok(url)
}

/// What a `cg_call` ended as when it did not reach (or finish at) the engine on purpose.
pub(crate) const CANCELLED: &str = "cancelled";

/// Why the page's call stopped before it was sent: the person pressed Cancel in the native dialog.
/// One fixed word, so the page can tell it from an engine error without parsing prose.
pub(crate) fn cancelled_error() -> String {
    CANCELLED.to_string()
}

/// The part of `cg_call` that decides whether a call goes out: the URL boundary, the allow-list
/// and, for a route marked `!`, the NATIVE confirmation. `send` is only called when all three
/// pass, so a "no" provably makes no request (see the `confirmation` tests).
pub(crate) async fn authorize_and_send<A, F, Fut, T>(
    port: u16,
    path: &str,
    body: Option<&serde_json::Value>,
    asker: A,
    send: F,
) -> Result<T, String>
where
    A: confirm::Asker,
    F: FnOnce(Url) -> Fut,
    Fut: std::future::Future<Output = Result<T, String>>,
{
    let method = method_for(body.is_some());
    let url = authorize(port, method, path)?;
    if let Some(prompt) = confirm::prompt_for(route_table(), method, url.path(), body) {
        if !confirm::ask(asker, prompt).await {
            return Err(cancelled_error());
        }
    }
    send(url).await
}

/// The webview's ONLY way to reach the engine.
///
/// The token never crosses into JavaScript: the webview names a path, and this adds the
/// Authorization header on the Rust side. That way a rendering bug, or any content the webview
/// ends up displaying, cannot exfiltrate the credential — it was never in the page.
#[tauri::command]
pub(crate) async fn cg_call(
    app: tauri::AppHandle,
    state: tauri::State<'_, Engine>,
    path: String,
    body: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    // Snapshot the port and token, and refuse outright if the engine is known to be gone. The
    // guard is dropped before the await below — a std::sync lock held across an await would make
    // this future non-Send and, worse, could deadlock against the pump reporting a crash.
    let (port, token) = {
        let engine = lock(&state.state);
        if let EngineStatus::Stopped { detail } = &engine.status {
            // Named, not generic: this string is what the UI shows when a call races the crash
            // notification, and "engine stopped" is the whole explanation the user needs.
            return Err(format!("the CanonGraph engine is not running — {detail}"));
        }
        (engine.port, engine.token.clone())
    };

    // Only our own API surface is reachable. Without this, a `path` of "http://evil/..." would
    // turn this command into an open proxy that helpfully attaches the user's token — and a
    // `path` of "/api/v1/../../mcp" would reach the admin-capable MCP endpoint. `resolve_api_url`
    // hands back the *normalized* URL it approved, and we send exactly that: re-formatting a
    // string here would reopen the gap between what was checked and what was requested.
    // The allow-list is checked in the same step (`authorize`): a path under /api/v1/ that the
    // page does not use is refused HERE, before any request is built. A route marked `!` in the
    // list is also confirmed by the person in a native dialog the page cannot draw or click.
    let body_ref = body.as_ref();
    authorize_and_send(port, &path, body_ref, confirm::NativeAsker(app), |url| {
        send_to_engine(state.inner(), token, url, body.clone(), path.clone())
    })
    .await
}

/// The HTTP half of `cg_call`: one pooled, timed request to the engine, with the busy/timeout
/// retries for READS only. Reached only through `authorize_and_send`.
async fn send_to_engine(
    engine: &Engine,
    token: String,
    url: Url,
    body: Option<serde_json::Value>,
    path: String,
) -> Result<serde_json::Value, String> {
    let has_body = body.is_some();
    // One shared, pooled, TIMED client for the whole process — see HTTP_CLIENT. The per-request
    // override is what keeps a long ingest from inheriting the short default.
    let client = http_client()?;
    let timeout = request_timeout(url.path());
    // cg77: a call that only READS (every GET, and the POSTs that are questions) is asked again
    // when the engine answers "busy" or does not answer in time — an import holds the engine for
    // seconds at a time, and a person should not have to click twice. A call that CHANGES the
    // memory is never repeated here (the app retries the engine's explicit "busy" refusals, which
    // are only ever sent before anything was recorded).
    let idempotent = is_idempotent(url.path(), has_body);
    let mut attempt: usize = 0;
    loop {
        let req = match body.as_ref() {
            Some(b) => client.post(url.clone()).json(b),
            None => client.get(url.clone()),
        };
        let sent = req
            .timeout(timeout)
            .header("Authorization", format!("Bearer {token}"))
            .send()
            .await;
        let res = match sent {
            Ok(r) => r,
            Err(e) => {
                if e.is_timeout() {
                    // cg151: a read that timed out is not asked again (see the note below
                    // `BUSY_RETRY_DELAYS`): a second request doubles the work on a busy engine.
                    // Named distinctly on purpose: "unreachable" would send the user looking for a
                    // dead engine, and a timeout means the opposite — it is there and occupied.
                    return Err(busy_message(&path, timeout.as_secs()));
                }
                // cg158: reqwest's text carries the full URL (address, port, route); keep it out of the message.
                return Err(format!("sidecar unreachable: {}", e.without_url()));
            }
        };
        // It answered, so it is up — even a 4xx proves that. This is what promotes `starting` to
        // `running` without a separate health poll.
        lock(&engine.state).note_reachable();
        let status = res.status();
        let text = res.text().await.map_err(|e| format!("unreadable response: {e}"))?;
        if !status.is_success() {
            if idempotent && is_busy_answer(status.as_u16(), &text) && attempt < BUSY_RETRY_DELAYS.len()
            {
                let delay = BUSY_RETRY_DELAYS[attempt];
                attempt += 1;
                let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(delay)).await;
                continue;
            }
            // Surface the engine's own message — it is written for a human and usually names the
            // fix (a read-only lock, a missing admin role, an unreadable file).
            return Err(format!("{}: {}", status.as_u16(), text));
        }
        return serde_json::from_str(&text).map_err(|e| format!("malformed JSON from sidecar: {e}"));
    }
}

/// cg77: pauses before asking again after the engine answered a READ "busy" (409 `memory_in_use`
/// with `busy: true`, or 503). Three more tries over 7 s, then the answer is passed on.
pub(crate) const BUSY_RETRY_DELAYS: [Duration; 3] =
    [Duration::from_secs(1), Duration::from_secs(2), Duration::from_secs(4)];

// cg151: a READ that timed out is NOT asked again (there used to be one retry). The engine cannot
// cancel the first request, so a second one only doubles the work on an engine that is already busy;
// the page waits and asks again later, calmly. A refused connection is not a timeout and is not
// affected; the 503 / 409-busy retries above are unchanged.

/// cg77: whether asking again can do no harm. Every GET; and the POSTs that are questions (search,
/// query, resolve, the table reads, the previews). Takes the NORMALIZED path.
pub(crate) fn is_idempotent(path: &str, has_body: bool) -> bool {
    if !has_body {
        return true;
    }
    let Some(rest) = path.strip_prefix("/api/v1/") else {
        return false;
    };
    let endpoint = rest.split('?').next().unwrap_or("");
    matches!(
        endpoint,
        "search"
            | "query"
            | "resolve"
            | "tables/query"
            | "tables/ask"
            | "tables/read"
            | "tables/aggregate"
            | "schema/preview"
            | "prune/preview"
    )
}

/// cg77: the engine says it is occupied, not broken: 503, or the 409 `memory_in_use` it sends with
/// `busy: true` when a bounded wait for the write lock or the database ran out.
pub(crate) fn is_busy_answer(status: u16, body: &str) -> bool {
    status == 503 || (status == 409 && body.contains("memory_in_use") && body.contains("busy"))
}

/// cg77: what the person reads when the engine did not answer in time. HONEST: the engine is
/// working (an import, a re-index), nothing is lost, and it will answer — not "it may be stuck,
/// restart it". The shape "did not answer <path> within <N>s" is kept: the app recognizes it as a
/// busy engine (`isEngineBusy`) and asks again calmly.
pub(crate) fn busy_message(path: &str, secs: u64) -> String {
    format!(
        "CanonGraph is busy right now — it did not answer {path} within {secs}s. It is working \
         through your files in the background and nothing is lost; it will answer as soon as it \
         can."
    )
}

/// The transport's two failure modes that are invisible until a user hits them: a request that
/// never comes back, and a connection pool that is thrown away before it can be reused.
#[cfg(test)]
mod http {
    use super::{
        build_http_client, http_client, request_timeout, HTTP_CONNECT_TIMEOUT, HTTP_INGEST_TIMEOUT,
        HTTP_REQUEST_TIMEOUT,
    };
    use std::net::TcpListener;
    use std::time::{Duration, Instant};

    #[test]
    fn the_deadlines_are_the_ones_that_were_reasoned_about() {
        // Pinned as values, not as an ordering: "ingest is longer" would still pass if someone
        // set the ordinary timeout to a millisecond.
        assert_eq!(HTTP_REQUEST_TIMEOUT, Duration::from_secs(60));
        assert_eq!(HTTP_INGEST_TIMEOUT, Duration::from_secs(1800));
        assert_eq!(HTTP_CONNECT_TIMEOUT, Duration::from_secs(5));
    }

    #[test]
    fn only_the_ingest_family_gets_the_long_deadline() {
        // DELIBERATE BREAK (confirmed failing, then restored): change `request_timeout`'s ingest
        // match arm to return HTTP_REQUEST_TIMEOUT. The first assertion fails — which is the
        // ingest-times-out-at-60s bug the long deadline exists to prevent.
        assert_eq!(request_timeout("/api/v1/ingest_file"), HTTP_INGEST_TIMEOUT);
        assert_eq!(request_timeout("/api/v1/ingest"), HTTP_INGEST_TIMEOUT);
        assert_eq!(request_timeout("/api/v1/ingest_document"), HTTP_INGEST_TIMEOUT);

        // Everything the UI actually calls, and which must NOT inherit a 30-minute deadline —
        // that would put back the never-resolving spinner for every read path in the app.
        for path in [
            "/api/v1/search",
            "/api/v1/documents",
            "/api/v1/viewdata",
            "/api/v1/proposals",
            "/api/v1/proposals/accept",
            "/api/v1/document/abc123",
            "/api/v1/clients",
            "/api/v1/profiles",
        ] {
            assert_eq!(request_timeout(path), HTTP_REQUEST_TIMEOUT, "wrong deadline for {path}");
        }

        // A prefix lookalike is not the ingest family: the match is on the whole first segment.
        assert_eq!(request_timeout("/api/v1/ingestion_report"), HTTP_REQUEST_TIMEOUT);
        // And a path that never went through resolve_api_url gets the safe default.
        assert_eq!(request_timeout("/mcp"), HTTP_REQUEST_TIMEOUT);
        assert_eq!(request_timeout(""), HTTP_REQUEST_TIMEOUT);
    }

    #[test]
    fn s9a_slow_read_routes_get_ten_minutes_and_lookalikes_do_not() {
        let ten = Duration::from_secs(600);
        for r in ["tables", "changes", "imports", "memory_status", "recall_check", "overview"] {
            assert_eq!(request_timeout(&format!("/api/v1/{r}")), ten, "{r}");
            assert_eq!(request_timeout(&format!("/api/v1/{r}/sub")), ten, "{r}/sub");
        }
        for r in ["tables_extra", "overviews", "importsx", "table", "change"] {
            assert_eq!(request_timeout(&format!("/api/v1/{r}")), HTTP_REQUEST_TIMEOUT, "{r}");
        }
        assert_eq!(request_timeout("/tables"), HTTP_REQUEST_TIMEOUT);
        assert_eq!(request_timeout("/api/v1/ingest"), HTTP_INGEST_TIMEOUT);
        assert_eq!(request_timeout("/api/v1/search"), HTTP_REQUEST_TIMEOUT);
    }

    #[test]
    fn the_client_is_built_once_and_shared() {
        // DELIBERATE BREAK (confirmed failing, then restored): replace the `HTTP_CLIENT.get_or_init`
        // body of `http_client` with
        //   `Ok(Box::leak(Box::new(build_http_client(HTTP_REQUEST_TIMEOUT, HTTP_CONNECT_TIMEOUT).unwrap())))`
        // — i.e. a fresh client (and a fresh, immediately-orphaned connection pool) per call, which
        // is exactly what `reqwest::Client::new()` inside `cg_call` used to do. The pointers then
        // differ and this fails.
        let first = http_client().expect("the shared client must build") as *const _;
        let second = http_client().expect("the shared client must build") as *const _;
        assert_eq!(first, second, "cg_call is building a new Client (and pool) per request");
    }

    #[test]
    fn a_request_to_a_black_hole_gives_up_instead_of_hanging_forever() {
        // THE DEFECT, reproduced: a peer that accepts the connection and then never answers is
        // what a wedged engine looks like from here — not a refused connection, a silent one.
        //
        // DELIBERATE BREAK (confirmed failing, then restored): remove `.timeout(request)` from
        // `build_http_client`. The request never returns, `recv_timeout` expires, and the test
        // fails on its own message — the same "nothing ever happens" the user sees today.
        let listener = TcpListener::bind("127.0.0.1:0").expect("could not bind a black hole");
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            // Hold every accepted stream open, forever, saying nothing.
            let mut held = Vec::new();
            while let Ok((stream, _)) = listener.accept() {
                held.push(stream);
            }
        });

        // Run the request on the same async runtime the real `cg_call` runs on, and report back
        // over a channel so the test thread can put its OWN bound on how long it waits — without
        // that, removing the timeout would hang the test harness instead of failing it.
        let (tx, rx) = std::sync::mpsc::channel();
        tauri::async_runtime::spawn(async move {
            let client = build_http_client(Duration::from_millis(250), Duration::from_millis(250))
                .expect("client must build");
            let started = Instant::now();
            let outcome =
                client.get(format!("http://127.0.0.1:{port}/api/v1/memory_status")).send().await;
            let _ = tx.send((outcome.err().map(|e| e.is_timeout()), started.elapsed()));
        });

        let (is_timeout, elapsed) = rx.recv_timeout(Duration::from_secs(5)).expect(
            "the request never came back — the client has no request timeout, which is precisely \
             the defect: the invoke promise stays pending and the UI shows 'Loading…' forever",
        );
        assert_eq!(
            is_timeout,
            Some(true),
            "expected the request to fail with a TIMEOUT (got {is_timeout:?}); any other error \
             would mean this test is measuring the wrong thing"
        );
        assert!(
            elapsed < Duration::from_secs(3),
            "gave up, but only after {elapsed:?} — the configured deadline was 250ms"
        );
    }
}

#[cfg(test)]
mod tests {
    use super::resolve_api_url;

    /// Any port works; a non-default one keeps the port assertion honest (80 would be elided by
    /// `port_or_known_default` on both sides and prove nothing).
    const PORT: u16 = 54321;

    /// Assert a path is allowed, and return the URL string we would actually request — so the
    /// test can also pin the DESTINATION, not merely the verdict.
    fn allow(path: &str) -> String {
        match resolve_api_url(PORT, path) {
            Ok(url) => url.to_string(),
            Err(e) => panic!("expected {path:?} to be allowed, got refusal: {e}"),
        }
    }

    /// Assert a path is refused. Any accidental `Ok` prints the URL it would have hit, because
    /// that — not the boolean — is what tells you how bad the hole is.
    fn deny(path: &str) {
        if let Ok(url) = resolve_api_url(PORT, path) {
            panic!("expected {path:?} to be REFUSED, but it resolved to {url}");
        }
    }

    #[test]
    fn allows_an_ordinary_api_path() {
        assert_eq!(allow("/api/v1/documents"), "http://127.0.0.1:54321/api/v1/documents");
    }

    #[test]
    fn allows_a_query_string() {
        // The UI really sends these (?offset= for paging, ?max_chars= for document previews),
        // so a fix that broke them would be caught here rather than in the app.
        assert_eq!(
            allow("/api/v1/documents?offset=40&max_chars=2000"),
            "http://127.0.0.1:54321/api/v1/documents?offset=40&max_chars=2000"
        );
    }

    #[test]
    fn rejects_traversal_to_the_mcp_endpoint() {
        // The original defect. `/api/v1/` is a literal prefix of this string, so the old
        // starts_with check passed it — and the URL parser then delivered it to /mcp with the
        // app's admin bearer token attached.
        deny("/api/v1/../../mcp");
    }

    #[test]
    fn rejects_traversal_out_of_the_api_tree() {
        deny("/api/v1/../../../etc/passwd");
    }

    #[test]
    fn rejects_percent_encoded_traversal() {
        deny("/api/v1/%2e%2e%2f%2e%2e%2fmcp");
        deny("/api/v1/%2E%2E/%2E%2E/mcp");
        // Mixed spellings: the URL spec treats ".%2e" and "%2e." as double-dot segments too.
        deny("/api/v1/.%2e/.%2e/mcp");
    }

    #[test]
    fn rejects_an_absolute_url() {
        // Without the pre-check this would parse as an absolute URL and win over the base,
        // turning cg_call into an open proxy that volunteers the token to another host.
        deny("http://evil.example/x");
        deny("https://evil.example/api/v1/documents");
    }

    #[test]
    fn rejects_a_protocol_relative_url() {
        // Looks like a path (leading slash), resolves to another authority.
        deny("//evil.example/x");
        deny("//evil.example/api/v1/documents");
    }

    #[test]
    fn rejects_a_non_api_path() {
        deny("/mcp");
        deny("/");
        deny("/api/v2/documents");
        // A prefix-lookalike: the boundary is the /api/v1/ *segment*, not the characters.
        deny("/api/v1evil/documents");
    }

    #[test]
    fn rejects_a_path_without_a_leading_slash() {
        // Relative paths resolve against the base's directory, which is not a guarantee we want
        // to reason about — refuse them outright.
        deny("api/v1/documents");
        deny("");
    }

    #[test]
    fn rejects_a_smuggled_authority() {
        // Userinfo and an off-box host, both of which would still satisfy a naive prefix check.
        deny("http://127.0.0.1:54321@evil.example/api/v1/documents");
        deny("http://evil.example:54321/api/v1/documents");
    }

    #[test]
    fn rejects_a_different_port_on_loopback() {
        // Another local service is not our sidecar, and must not receive our token.
        deny("http://127.0.0.1:1/api/v1/documents");
    }

    #[test]
    fn rejects_backslash_traversal() {
        // The URL parser folds "\" into "/" for http, so this is a traversal wearing a costume.
        deny("/api/v1/..\\..\\mcp");
    }

    #[test]
    fn allows_traversal_that_lands_back_inside_the_api_tree() {
        // We validate the DESTINATION, not the spelling. This one normalizes to a legal path, so
        // allowing it is correct — and the URL we send is the normalized one, never the raw text.
        assert_eq!(
            allow("/api/v1/foo/../documents"),
            "http://127.0.0.1:54321/api/v1/documents"
        );
    }

    #[test]
    fn refusal_message_keeps_the_shape_the_ui_renders() {
        let err = resolve_api_url(PORT, "/api/v1/../../mcp").unwrap_err();
        assert_eq!(
            err,
            "refusing to call \"/api/v1/../../mcp\": only /api/v1/ paths are allowed"
        );
    }
}

#[cfg(test)]
mod busy {
    use super::{busy_message, is_busy_answer, is_idempotent, BUSY_RETRY_DELAYS};

    #[test]
    fn reads_are_asked_again_and_writes_are_not() {
        assert!(is_idempotent("/api/v1/documents", false));
        assert!(is_idempotent("/api/v1/search", true));
        assert!(is_idempotent("/api/v1/tables/query", true));
        assert!(is_idempotent("/api/v1/schema/preview", true));
        // anything that changes the memory is NOT repeated by the shell
        assert!(!is_idempotent("/api/v1/redact", true));
        assert!(!is_idempotent("/api/v1/facts/alias", true));
        assert!(!is_idempotent("/api/v1/activity/undo", true));
        assert!(!is_idempotent("/api/v1/schema/apply", true));
        assert!(!is_idempotent("/api/v1/ingest_file", true));
    }

    #[test]
    fn busy_answers_are_recognised() {
        assert!(is_busy_answer(503, "{}"));
        assert!(is_busy_answer(409, r#"{"reason":"memory_in_use","busy":true}"#));
        // some other conflict is not "busy"
        assert!(!is_busy_answer(409, r#"{"reason":"retract_refused"}"#));
        assert!(!is_busy_answer(400, r#"{"error":"busy"}"#));
        assert!(!is_busy_answer(500, "internal error"));
    }

    #[test]
    fn the_timeout_text_is_honest_and_keeps_the_shape_the_app_recognises() {
        let m = busy_message("/api/v1/documents", 60);
        assert!(m.contains("did not answer /api/v1/documents within 60s"));
        assert!(m.contains("nothing is lost"));
        // the old advice is gone
        assert!(!m.contains("restart the engine"));
        assert!(!m.contains("stuck"));
    }

    #[test]
    fn retries_are_bounded() {
        assert!(BUSY_RETRY_DELAYS.len() <= 3);
        assert!(BUSY_RETRY_DELAYS.iter().map(|d| d.as_secs()).sum::<u64>() <= 10);
    }
}

/// The route allow-list: what the matcher accepts, refuses, and how it reads its table.
#[cfg(test)]
mod allowlist {
    use super::{authorize, method_for, route_allowed, RouteTable, ALLOWED_ROUTES};

    const PORT: u16 = 54321;

    fn ok(method: &str, path: &str) {
        assert!(route_allowed(method, path), "{method} {path} should be allowed");
    }
    fn no(method: &str, path: &str) {
        assert!(!route_allowed(method, path), "{method} {path} should be refused");
    }

    #[test]
    fn the_table_parses_with_no_malformed_line() {
        let t = RouteTable::parse(ALLOWED_ROUTES);
        assert!(t.malformed.is_empty(), "malformed lines: {:?}", t.malformed);
        assert!(t.rules.len() > 60, "only {} rules parsed", t.rules.len());
    }

    #[test]
    fn a_listed_route_is_allowed_with_the_listed_method_only() {
        ok("GET", "/api/v1/topology");
        ok("POST", "/api/v1/search");
        no("GET", "/api/v1/search");
        no("POST", "/api/v1/topology");
        // listed for both
        ok("GET", "/api/v1/profiles");
        ok("POST", "/api/v1/profiles");
    }

    #[test]
    fn an_unlisted_engine_route_is_refused() {
        // Real engine routes the page never calls: the curator, the MCP-adjacent verbs, redaction.
        no("POST", "/api/v1/redact");
        no("POST", "/api/v1/llm/endpoint");
        no("GET", "/api/v1/llm/endpoint");
        no("POST", "/api/v1/prune/commit");
        no("POST", "/api/v1/curator/run");
        no("POST", "/api/v1/ingest");
        no("GET", "/api/v1/");
        no("GET", "/api/v1");
        no("GET", "/api/v1/nonsense");
    }

    #[test]
    fn other_methods_and_odd_spellings_of_the_method_are_refused() {
        no("DELETE", "/api/v1/profiles");
        no("PUT", "/api/v1/profiles");
        no("get", "/api/v1/profiles");
        no("", "/api/v1/profiles");
    }

    #[test]
    fn the_method_follows_the_body_like_cg_call_does() {
        assert_eq!(method_for(false), "GET");
        assert_eq!(method_for(true), "POST");
    }

    #[test]
    fn a_fixed_route_is_not_a_prefix() {
        no("GET", "/api/v1/profiles/");
        no("GET", "/api/v1/profiles/extra");
        no("POST", "/api/v1/profiles/delete/extra");
        no("POST", "/api/v1/profiles/deleted");
        no("POST", "/api/v1/profiles/DELETE");
        no("GET", "/api/v1/topology/x");
        no("GET", "/api/v1//topology");
        no("GET", "/api/v1/topology//");
    }

    #[test]
    fn a_parameter_is_one_non_empty_segment() {
        ok("GET", "/api/v1/entity/Ada%20Lovelace");
        ok("GET", "/api/v1/entity/e_8f3a");
        ok("GET", "/api/v1/neighbors/e_8f3a");
        ok("GET", "/api/v1/documents/d1/removal_preview");
        ok("POST", "/api/v1/documents/d1/forget");
        // empty, or more than one segment
        no("GET", "/api/v1/entity/");
        no("GET", "/api/v1/entity");
        no("GET", "/api/v1/entity/a/b");
        no("POST", "/api/v1/documents//forget");
        no("POST", "/api/v1/documents/a/b/forget");
        // the fixed tail must be exact
        no("POST", "/api/v1/documents/d1/forget/");
        no("POST", "/api/v1/documents/d1/forgetx");
        no("POST", "/api/v1/documents/d1");
        // right shape, wrong method
        no("POST", "/api/v1/entity/e_8f3a");
        no("GET", "/api/v1/documents/d1/forget");
    }

    #[test]
    fn a_parameter_cannot_smuggle_a_separator_or_a_dot_segment() {
        no("GET", "/api/v1/entity/a%2Fb");
        no("GET", "/api/v1/entity/a%2fb");
        no("GET", "/api/v1/entity/a%5Cb");
        no("GET", "/api/v1/entity/a%5cb");
        no("GET", "/api/v1/entity/..");
        no("GET", "/api/v1/entity/.");
        no("GET", "/api/v1/entity/%2e%2e");
        no("GET", "/api/v1/entity/a%00b");
        no("GET", "/api/v1/entity/a\\b");
        // a literal "." inside a name is fine
        ok("GET", "/api/v1/entity/Acme%20Inc.");
    }

    #[test]
    fn a_name_that_is_a_fixed_route_does_not_borrow_a_parameter_rule() {
        // /documents/request_extraction is its own POST route; it must not match as a doc id of
        // anything, and a listed id route does not make the parent a prefix.
        ok("POST", "/api/v1/documents/request_extraction");
        no("GET", "/api/v1/documents/request_extraction");
        no("POST", "/api/v1/documents/d1/redate");
    }

    // ---- authorize: the URL boundary and the allow-list, in the order cg_call applies them ------

    fn go(method: &str, path: &str) -> Result<String, String> {
        authorize(PORT, method, path).map(|u| u.to_string())
    }

    #[test]
    fn authorize_returns_the_normalized_url_for_an_allowed_call() {
        assert_eq!(
            go("GET", "/api/v1/entity/Ada%20Lovelace?section=facts&offset=0").unwrap(),
            "http://127.0.0.1:54321/api/v1/entity/Ada%20Lovelace?section=facts&offset=0"
        );
        assert_eq!(go("POST", "/api/v1/search").unwrap(), "http://127.0.0.1:54321/api/v1/search");
    }

    #[test]
    fn a_query_string_does_not_change_which_route_it_is() {
        ok("GET", "/api/v1/topology");
        assert!(go("GET", "/api/v1/topology?x=1").is_ok());
        assert!(go("GET", "/api/v1/redact?x=/api/v1/topology").is_err());
        assert!(go("GET", "/api/v1/nonsense?next=/api/v1/topology").is_err());
    }

    #[test]
    fn authorize_refuses_traversal_encoded_dots_absolute_and_foreign_urls() {
        for p in [
            "/api/v1/../../mcp",
            "/api/v1/entity/../../../mcp",
            "/api/v1/%2e%2e/%2e%2e/mcp",
            "/api/v1/%2E%2E/mcp",
            "http://127.0.0.1:54321/api/v1/topology",
            "http://evil.example/api/v1/topology",
            "//evil.example/api/v1/topology",
            "https://127.0.0.1:54321/api/v1/topology",
            "http://127.0.0.1:9999/api/v1/topology",
            "http://user@127.0.0.1:54321/api/v1/topology",
            "api/v1/topology",
            "/api/v1/topology#frag",
            "/mcp",
            "/api/v1",
            "",
        ] {
            assert!(go("GET", p).is_err(), "{p:?} should be refused");
        }
    }

    #[test]
    fn a_harmless_dot_segment_is_collapsed_and_the_collapsed_route_is_what_is_checked() {
        // The URL parser folds `/./`; what is checked and what is sent are the same string.
        assert_eq!(go("GET", "/api/v1/./topology").unwrap(), "http://127.0.0.1:54321/api/v1/topology");
        // ...so a dot segment cannot be used to reach a route that is not listed.
        assert!(go("POST", "/api/v1/./redact").is_err());
        assert!(go("GET", "/api/v1/topology/../redact").is_err());
    }

    #[test]
    fn the_refusal_names_the_call_and_does_not_leak_the_table() {
        let e = go("POST", "/api/v1/redact").unwrap_err();
        assert!(e.contains("POST") && e.contains("/api/v1/redact"), "{e}");
        assert!(!e.contains("allowed_routes") && !e.contains("/api/v1/topology"), "{e}");
    }

    #[test]
    fn a_refusal_happens_without_any_port_being_listened_on() {
        // `authorize` is pure: no socket is opened to answer it, so a refusal can never be a
        // network call. (Nothing listens on port 1.)
        assert!(authorize(1, "POST", "/api/v1/redact").is_err());
    }
}
