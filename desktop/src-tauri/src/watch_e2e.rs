// cg33f — the folder watcher against a REAL engine, every behaviour, with real files, real FSEvents
// and the DEFAULT timings (debounce 1.5 s, stability window 1 s; only the periodic safety net is
// shortened to 10 s so the run does not take an hour). Not part of `cargo test`: it starts an
// engine, so it is #[ignore]d and run explicitly:
//
//   # from source
//   CG_E2E_ENGINE=source CG_E2E_PYTHON=<venv>/bin/python CG_E2E_REPO=<worktree> \
//   CG_E2E_SCRATCH=<an empty scratch dir> cargo test real_engine_scenarios -- --ignored --nocapture
//   # the frozen engine build.sh staged
//   CG_E2E_ENGINE=<worktree>/desktop/src-tauri/engine/cg-sidecar CG_E2E_SCRATCH=… cargo test …
//
// The engine runs with a temp CANONGRAPH_HOME under CG_E2E_SCRATCH, CG_TRANSPORT=http,
// CG_EXTRACTION_MODE=process (imports read by the ingest worker, as in the app), CG_SPOTTER=off
// (no model: what is under test is the watcher and the import path, not extraction) and
// CG_INGEST_ROOTS = the scratch folder. Nothing is written outside CG_E2E_SCRATCH.
//
// What cannot be real here, and is simulated through the same hooks the unit tests use:
//   * a cloud placeholder (SF_DATALESS) cannot be made without a File Provider — `dataless_override`;
//   * sleep — the wall clock is made to jump (`wall_ms`) and the stream is killed silently, which
//     is what a stream that died across sleep looks like from the inside.

use super::*;
use std::sync::atomic::AtomicU64;

struct HttpLink {
    port: u16,
    token: String,
}

impl HttpLink {
    fn call(&self, path: &str, body: Option<Value>) -> Result<Value, EngineErr> {
        let url = crate::proxy::resolve_api_url(self.port, path)
            .map_err(|e| EngineErr::Http { status: 400, body: json!({"error": e}) })?;
        let client = crate::proxy::http_client().map_err(EngineErr::Unavailable)?;
        let token = self.token.clone();
        let timeout = crate::proxy::request_timeout(url.path());
        tauri::async_runtime::block_on(async move {
            let req = match &body {
                Some(b) => client.post(url).json(b),
                None => client.get(url),
            };
            let res = req.timeout(timeout).header("Authorization", format!("Bearer {token}")).send().await
                .map_err(|e| EngineErr::Unavailable(e.to_string()))?;
            let status = res.status().as_u16();
            let v: Value = res.json().await.unwrap_or(json!({}));
            if status >= 400 { Err(EngineErr::Http { status, body: v }) } else { Ok(v) }
        })
    }
}

impl EngineLink for HttpLink {
    fn get(&self, p: &str) -> Result<Value, EngineErr> { self.call(p, None) }
    fn post(&self, p: &str, b: Value) -> Result<Value, EngineErr> { self.call(p, Some(b)) }
}

struct Engine {
    child: std::process::Child,
    port: u16,
    token: String,
}

impl Engine {
    fn start(scratch: &Path, folder: &Path) -> Engine {
        let kind = std::env::var("CG_E2E_ENGINE").expect("set CG_E2E_ENGINE=source or a cg-sidecar path");
        let port = {
            let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            l.local_addr().unwrap().port()
        };
        let token = format!("e2e-{}", rand::random::<u64>());
        let mut cmd = if kind == "source" {
            let py = std::env::var("CG_E2E_PYTHON").expect("set CG_E2E_PYTHON");
            let repo = std::env::var("CG_E2E_REPO").expect("set CG_E2E_REPO");
            let mut c = std::process::Command::new(py);
            c.args(["-c", "import sys; from canongraph.cli import main; sys.argv=['canongraph','serve']; main()"])
                .env("PYTHONPATH", &repo)
                .env("CG_PORT", port.to_string())
                .current_dir(&repo);
            c
        } else {
            let mut c = std::process::Command::new(&kind);
            c.args(["--port", &port.to_string()]);
            c
        };
        let log = std::fs::File::create(scratch.join("engine.log")).unwrap();
        cmd.env("CANONGRAPH_HOME", scratch.join("home"))
            .env("CG_TRANSPORT", "http")
            .env("CG_AUTH_TOKEN", &token)
            .env("CG_EXTRACTION_MODE", "process")
            .env("CG_SPOTTER", "off")
            .env("CG_INGEST_ROOTS", folder)
            .env("CG_PARENT_PID", std::process::id().to_string())
            .env("HF_HUB_OFFLINE", "1")
            .env_remove("CANONGRAPH_PROFILE")
            .env_remove("CG_DATA_DIR")
            .env_remove("CG_TOPOLOGY")
            .stdout(log.try_clone().unwrap())
            .stderr(log);
        let child = cmd.spawn().expect("could not start the engine");
        let e = Engine { child, port, token };
        let t = Instant::now();
        while e.link().get("/api/v1/profiles").is_err() {
            assert!(t.elapsed() < Duration::from_secs(180), "the engine never answered (see engine.log)");
            std::thread::sleep(Duration::from_millis(250));
        }
        println!("── engine ({kind}) up on :{port} in {:.1}s", t.elapsed().as_secs_f32());
        e
    }

    fn link(&self) -> HttpLink {
        HttpLink { port: self.port, token: self.token.clone() }
    }

    fn kill(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.kill();
    }
}

/// doc_id -> current version number (from `docver:<id>:v<n>`).
fn docs(link: &HttpLink) -> HashMap<String, u32> {
    let v = link.get("/api/v1/documents?limit=1000").unwrap_or(json!({}));
    v["documents"].as_array().cloned().unwrap_or_default().iter().map(|d| {
        let id = d["doc_id"].as_str().unwrap_or("").to_string();
        let ver = d["document_version_id"].as_str().and_then(|s| s.rsplit(":v").next()).and_then(|n| n.parse().ok()).unwrap_or(0);
        (id, ver)
    }).collect()
}

/// doc_id -> (file name, state)
fn sources(link: &HttpLink) -> HashMap<String, (String, String)> {
    let v = link.get("/api/v1/sources").unwrap_or(json!({}));
    v["sources"].as_object().cloned().unwrap_or_default().into_iter().map(|(k, s)| {
        (k, (s["path"].as_str().unwrap_or("").to_string(), s["state"].as_str().unwrap_or("").to_string()))
    }).collect()
}

/// file name -> number of engine import rows for files of that name (any folder).
fn import_rows(link: &HttpLink) -> HashMap<String, usize> {
    let mut out = HashMap::new();
    for p in import_paths(link).keys() {
        let name = Path::new(p).file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        *out.entry(name).or_insert(0) += 1;
    }
    out
}

/// file PATH -> number of engine import rows for it (the durable queue keeps one row per file).
fn import_paths(link: &HttpLink) -> HashMap<String, usize> {
    let v = link.get("/api/v1/imports").unwrap_or(json!({}));
    let mut out = HashMap::new();
    for i in v["items"].as_array().cloned().unwrap_or_default() {
        *out.entry(i["path"].as_str().unwrap_or("").to_string()).or_insert(0) += 1;
    }
    out
}

fn wait_until(limit: Duration, mut f: impl FnMut() -> bool) -> Result<Duration, String> {
    let t = Instant::now();
    while t.elapsed() < limit {
        if f() {
            return Ok(t.elapsed());
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    Err(format!("not within {}s", limit.as_secs()))
}

fn write(p: &Path, body: &str) {
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, body).unwrap();
}

fn para(topic: &str, n: usize) -> String {
    format!("# {topic}\n\nThis note number {n} is about {topic}. Acme Corp and Northwind Bank discussed {topic} \
             on day {n}; the minutes record who said what and when.\n")
}

struct Run {
    watcher: Arc<Watcher>,
    log: Arc<Mutex<Vec<Activity>>>,
}

fn start_watcher(state: &Path, link: HttpLink, skew: Arc<AtomicU64>, cloud: Arc<Mutex<HashSet<PathBuf>>>) -> Run {
    let log: Arc<Mutex<Vec<Activity>>> = Arc::default();
    let l2 = log.clone();
    let started = Instant::now();
    let quiet = std::env::var("CG_E2E_VERBOSE").is_err();
    let sink: Sink = Arc::new(move |a: &Activity| {
        if !quiet || !matches!(a.kind, "queued" | "ingested" | "unchanged") {
            println!("    [{:>6.1}s] {:<16} {:<28} {}{}", started.elapsed().as_secs_f32(), a.kind,
                     Path::new(&a.path).file_name().unwrap_or_default().to_string_lossy(),
                     a.reason.clone().map(|r| format!("reason={r} ")).unwrap_or_default(),
                     a.detail.clone().unwrap_or_default());
        }
        lock(&l2).push(a.clone());
    });
    let tuning = Tuning { rescan_every: Duration::from_secs(10), ..Tuning::default() };
    let mut core = Core::new(state.to_path_buf(), tuning, Arc::new(link), sink);
    core.wall_ms = Arc::new(move || now_ms() + skew.load(Ordering::SeqCst));
    core.dataless_override = Some(Arc::new(move |p: &Path| lock(&cloud).contains(p)));
    Run { watcher: Watcher::start(core), log }
}

impl Run {
    fn idle(&self, limit: Duration) -> Result<Duration, String> {
        let t = Instant::now();
        wait_until(limit, || {
            if !lock(&self.watcher.core).idle() {
                return false;
            }
            std::thread::sleep(Duration::from_millis(2600)); // longer than debounce + window
            lock(&self.watcher.core).idle()
        })?;
        Ok(t.elapsed())
    }
    fn count(&self, kind: &str, name: &str) -> usize {
        lock(&self.log).iter().filter(|a| a.kind == kind && Path::new(&a.path).file_name().map(|n| n == name).unwrap_or(false)).count()
    }
    fn view(&self, id: &str) -> WatchView {
        lock(&self.watcher.core).view(id).unwrap()
    }
}

#[test]
#[ignore]
fn real_engine_scenarios() {
    let scratch = PathBuf::from(std::env::var("CG_E2E_SCRATCH").expect("set CG_E2E_SCRATCH (an empty scratch dir)"));
    let _ = std::fs::remove_dir_all(&scratch);
    std::fs::create_dir_all(&scratch).unwrap();
    let scratch = std::fs::canonicalize(&scratch).unwrap();
    let folder = scratch.join("Watched");
    let state = scratch.join("watch-state");
    std::fs::create_dir_all(&folder).unwrap();
    let mut engine = Engine::start(&scratch, &folder);
    let link = engine.link();
    let memory = link.get("/api/v1/profiles").unwrap()["active"].as_str().unwrap().to_string();
    let skew = Arc::new(AtomicU64::new(0));
    let cloud: Arc<Mutex<HashSet<PathBuf>>> = Arc::default();
    let mut results: Vec<(String, Result<String, String>)> = Vec::new();
    let mut record = |name: &str, r: Result<String, String>| {
        println!("{} {name}: {}", if r.is_ok() { "PASS" } else { "FAIL" }, match &r { Ok(s) | Err(s) => s });
        results.push((name.to_string(), r));
    };

    // ── 1. the initial bulk import (nested folders, junk among the documents) ──────────────────
    let mut expected: HashSet<String> = HashSet::new();
    let kinds = ["md", "txt", "csv", "html", "json"];
    for i in 0..30 {
        let ext = kinds[i % kinds.len()];
        let sub = match i % 3 { 0 => "", 1 => "notes/", _ => "deep/a/b/c/" };
        let name = format!("doc{i:02}.{ext}");
        let body = match ext {
            "csv" => format!("company,city,year\nAcme Corp,Rotterdam,{}\nNorthwind Bank,Oslo,{}\n", 2000 + i, 2001 + i),
            "html" => format!("<html><body><h1>Note {i}</h1><p>{}</p></body></html>", para("harbour cranes", i)),
            "json" => format!("{{\"note\": {i}, \"text\": \"Acme Corp signed contract {i} with Northwind Bank\"}}"),
            _ => para("terminal operations", i),
        };
        write(&folder.join(format!("{sub}{name}")), &body);
        expected.insert(name);
    }
    for (rel, body) in [("plan.md", para("the plan", 1)), ("draft.md", para("a draft", 2)), ("old.md", para("old news", 3)),
                        ("a/b/memo.md", para("a memo", 4)), ("q3/one.md", para("q3 one", 5)), ("q3/two.md", para("q3 two", 6)),
                        ("q3/inner/three.md", para("q3 three", 7))] {
        write(&folder.join(rel), &body);
        expected.insert(Path::new(rel).file_name().unwrap().to_string_lossy().into_owned());
    }
    for junk in [".DS_Store", "~$Budget.docx", "report.pdf.crdownload", "node_modules/pkg/README.md", ".git/notes.md",
                 "photo.raw", "build/out.md", ".hidden.md"] {
        write(&folder.join(junk), "not a document");
    }
    let run = start_watcher(&state, engine.link(), skew.clone(), cloud.clone());
    let t = Instant::now();
    let id = run.watcher.add(&folder, &memory, WatchKind::Folder).unwrap().spec.id;
    let r = wait_until(Duration::from_secs(600), || docs(&link).len() == expected.len()).and_then(|_| {
        let searchable = t.elapsed();
        run.idle(Duration::from_secs(120))?;
        let d = docs(&link);
        let got: HashSet<String> = d.keys().cloned().collect();
        if got != expected {
            return Err(format!("documents differ: extra {:?} missing {:?}", got.difference(&expected).collect::<Vec<_>>(),
                               expected.difference(&got).collect::<Vec<_>>()));
        }
        let rows = import_rows(&link);
        for junk in [".DS_Store", "~$Budget.docx", "report.pdf.crdownload", "README.md", "notes.md", "photo.raw", "out.md", ".hidden.md"] {
            if rows.contains_key(junk) {
                return Err(format!("{junk} reached the engine"));
            }
        }
        Ok(format!("{} documents in {:.1}s (all imported), watcher idle at {:.1}s; junk never sent",
                   expected.len(), searchable.as_secs_f32(), t.elapsed().as_secs_f32()))
    });
    record("initial bulk import (37 files, nested, 8 junk)", r);

    // ── 2. adding a file ───────────────────────────────────────────────────────────────────────
    write(&folder.join("notes/added.md"), &para("a new file", 40));
    let r = wait_until(Duration::from_secs(60), || docs(&link).contains_key("added.md"))
        .map(|d| format!("searchable {:.1}s after the write", d.as_secs_f32()));
    record("add a file", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 3. modifying a file -> a new version of the same document ──────────────────────────────
    let before = docs(&link).len();
    write(&folder.join("plan.md"), &format!("{}\nRevised: the terminal opens in June.\n", para("the plan", 1)));
    let r = wait_until(Duration::from_secs(60), || docs(&link).get("plan.md") == Some(&2)).and_then(|d| {
        let n = docs(&link).len();
        if n != before { return Err(format!("document count moved {before} -> {n}")); }
        Ok(format!("version 2 of plan.md {:.1}s after the save; no new document", d.as_secs_f32()))
    });
    record("modify a file", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 4. deleting a file -> archived, never forgotten ────────────────────────────────────────
    std::fs::remove_file(folder.join("old.md")).unwrap();
    let r = wait_until(Duration::from_secs(60), || sources(&link).get("old.md").map(|s| s.1 == "missing").unwrap_or(false)).and_then(|d| {
        if !docs(&link).contains_key("old.md") { return Err("the document was forgotten".into()); }
        Ok(format!("source 'missing' {:.1}s after the delete; document kept", d.as_secs_f32()))
    });
    record("delete a file", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 5. rename / move a file -> same doc_id ─────────────────────────────────────────────────
    let before = docs(&link);
    std::fs::rename(folder.join("draft.md"), folder.join("final.md")).unwrap();
    std::fs::create_dir_all(folder.join("x/y")).unwrap();
    std::fs::rename(folder.join("a/b/memo.md"), folder.join("x/y/memo-moved.md")).unwrap();
    let final_p = folder.join("final.md").to_string_lossy().into_owned();
    let memo_p = folder.join("x/y/memo-moved.md").to_string_lossy().into_owned();
    let r = wait_until(Duration::from_secs(60), || {
        let s = sources(&link);
        s.get("draft.md").map(|x| x.0 == final_p).unwrap_or(false) && s.get("memo.md").map(|x| x.0 == memo_p).unwrap_or(false)
    }).and_then(|d| {
        run.idle(Duration::from_secs(60))?;
        let after = docs(&link);
        if after != before { return Err(format!("documents changed: {:?}", after.keys().filter(|k| !before.contains_key(*k)).collect::<Vec<_>>())); }
        let s = sources(&link);
        if s["draft.md"].1 != "present" || s["memo.md"].1 != "present" { return Err("moved file not 'present'".into()); }
        Ok(format!("both moves recognised in {:.1}s; same doc_ids, same versions, paths updated", d.as_secs_f32()))
    });
    record("rename + move a file", r);

    // ── 6. a nested folder renamed inside the watch ───────────────────────────────────────────
    let before = docs(&link);
    let missing_before = lock(&run.log).iter().filter(|a| a.kind == "missing").count();
    std::fs::rename(folder.join("q3"), folder.join("2024-q3")).unwrap();
    let r = wait_until(Duration::from_secs(60), || {
        let s = sources(&link);
        ["one.md", "two.md", "three.md"].iter().all(|d| s.get(*d).map(|x| x.0.contains("/2024-q3/") && x.1 == "present").unwrap_or(false))
    }).and_then(|d| {
        run.idle(Duration::from_secs(60))?;
        if docs(&link) != before { return Err("documents changed".into()); }
        let m = lock(&run.log).iter().filter(|a| a.kind == "missing").count() - missing_before;
        if m != 0 { return Err(format!("{m} files were archived on the way")); }
        Ok(format!("3 files (one two levels down) moved in {:.1}s; nothing archived", d.as_secs_f32()))
    });
    record("rename a nested folder", r);

    // ── 7. hidden and temporary files; a finished download ────────────────────────────────────
    let n = docs(&link).len();
    for junk in [".DS_Store", "notes/~$Q3 Budget.docx", ".hidden2.md", "notes/plan.md.swp", "notes/.~lock.x.odt#", "notes/x.tmp"] {
        write(&folder.join(junk), "litter");
    }
    let part = folder.join("notes/download.html.crdownload");
    let mut body = String::from("<html><body><p>");
    for i in 0..6 {
        body.push_str(&para("a slow download", i));
        write(&part, &body);
        std::thread::sleep(Duration::from_millis(300));
    }
    body.push_str("</p></body></html>");
    write(&part, &body);
    std::fs::rename(&part, folder.join("notes/download.html")).unwrap();
    let r = wait_until(Duration::from_secs(60), || docs(&link).contains_key("download.html")).and_then(|d| {
        run.idle(Duration::from_secs(60))?;
        let m = docs(&link).len();
        if m != n + 1 { return Err(format!("{} documents added, expected 1", m - n)); }
        let rows = import_rows(&link);
        let leaked: Vec<&String> = rows.keys().filter(|k| k.contains("crdownload") || k.starts_with('.') || k.starts_with("~$") || k.ends_with(".swp") || k.ends_with(".tmp")).collect();
        if !leaked.is_empty() { return Err(format!("reached the engine: {leaked:?}")); }
        if docs(&link)["download.html"] != 1 { return Err("the download was read more than once".into()); }
        Ok(format!("only the finished download added ({:.1}s after its rename), as one version", d.as_secs_f32()))
    });
    record("hidden + temporary files ignored", r);

    // ── 8. a cloud placeholder: waited for, never read, no failure loop ───────────────────────
    let ph = folder.join("notes/cloud-only.md");
    lock(&cloud).insert(ph.clone());
    write(&ph, &para("a file in the cloud", 50));
    std::thread::sleep(Duration::from_secs(25)); // two periodic rescans + rechecks
    let r = (|| {
        let waits = run.count("waiting_download", "cloud-only.md");
        if waits != 1 { return Err(format!("reported {waits} times")); }
        if import_rows(&link).contains_key("cloud-only.md") || docs(&link).contains_key("cloud-only.md") {
            return Err("the placeholder reached the engine (it would have been downloaded)".into());
        }
        let v = run.view(&id);
        if v.status.waiting_download != 1 || v.status.failed != 0 { return Err(format!("status {:?}", v.status)); }
        lock(&cloud).clear(); // "downloaded"
        let d = wait_until(Duration::from_secs(60), || docs(&link).contains_key("cloud-only.md"))?;
        Ok(format!("25 s as a placeholder: reported once, never sent, no failure; added {:.1}s after it became local", d.as_secs_f32()))
    })();
    record("cloud placeholder (simulated SF_DATALESS)", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 9. a burst of saves -> one ingest ──────────────────────────────────────────────────────
    let t9 = Instant::now();
    let bp = folder.join("notes/burst.md");
    for k in 0..40 {
        write(&bp, &format!("{}\nrevision {k}\n", para("a burst of saves", k)));
        std::thread::sleep(Duration::from_millis(40));
    }
    let burst = t9.elapsed();
    let r = wait_until(Duration::from_secs(60), || docs(&link).contains_key("burst.md")).and_then(|d| {
        run.idle(Duration::from_secs(60))?;
        std::thread::sleep(Duration::from_secs(3));
        let v = docs(&link)["burst.md"];
        if v != 1 { return Err(format!("{v} versions from one burst")); }
        let ingests = run.count("ingested", "burst.md");
        if ingests != 1 { return Err(format!("{ingests} ingests")); }
        Ok(format!("40 saves over {:.1}s -> 1 ingest, 1 version (searchable {:.1}s after the last save)", burst.as_secs_f32(), d.as_secs_f32()))
    });
    record("debounce a burst", r);

    // ── 10. a damaged file: one honest failure, never a loop ───────────────────────────────────
    std::fs::write(folder.join("notes/broken.docx"), b"PK\x03\x04 this is not really a zip archive at all").unwrap();
    let r = wait_until(Duration::from_secs(60), || run.view(&id).status.failures.iter().any(|f| f.path.ends_with("broken.docx"))).and_then(|d| {
        let reason = run.view(&id).status.failures.iter().find(|f| f.path.ends_with("broken.docx")).map(|f| f.reason.clone()).unwrap();
        std::thread::sleep(Duration::from_secs(22)); // two periodic rescans
        let tries = run.count("skipped", "broken.docx");
        if tries != 1 { return Err(format!("reported {tries} times")); }
        Ok(format!("declined in {:.1}s with reason '{reason}', shown in the status, not retried by 2 rescans", d.as_secs_f32()))
    });
    record("damaged file (failure with reason, no loop)", r);

    // ── 11. sleep / wake: a dead stream, a change made "while asleep" ──────────────────────────
    run.watcher.kill_stream_silently(&id);
    let r = (|| {
        write(&folder.join("notes/asleep.md"), &para("written while asleep", 60));
        skew.store(3_600_000, Ordering::SeqCst); // the Mac "slept" an hour
        let d = wait_until(Duration::from_secs(60), || docs(&link).contains_key("asleep.md"))?;
        wait_until(Duration::from_secs(10), || run.watcher.stream_count() == 1 && run.view(&id).status.live)?;
        run.idle(Duration::from_secs(60))?;
        // the periodic net is 10 s away at most; a live stream sees this in debounce + window
        let t2 = Instant::now();
        write(&folder.join("notes/after-wake.md"), &para("after waking", 61));
        let d2 = wait_until(Duration::from_secs(60), || docs(&link).contains_key("after-wake.md"))?;
        Ok(format!("asleep change added {:.1}s after the wake; stream re-armed; next change seen {:.1}s after its write",
                   d.as_secs_f32(), d2.as_secs_f32().min(t2.elapsed().as_secs_f32())))
    })();
    record("sleep/wake (re-arm + rescan)", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 12. the safety net: a dead stream, no wake — the periodic rescan still sees changes ───
    run.watcher.kill_stream_silently(&id);
    let r = (|| {
        let before = docs(&link);
        write(&folder.join("notes/unseen.md"), &para("nobody listening", 70));
        write(&folder.join("plan.md"), &format!("{}\nRevised again: July.\n", para("the plan", 1)));
        let d = wait_until(Duration::from_secs(60), || {
            let n = docs(&link);
            n.contains_key("unseen.md") && n.get("plan.md") == Some(&(before["plan.md"] + 1))
        })?;
        // re-arm for what follows
        run.watcher.arm(&id);
        Ok(format!("an add and an edit with NO stream picked up by the periodic rescan in {:.1}s", d.as_secs_f32()))
    })();
    record("periodic rescan safety net", r);
    let _ = run.idle(Duration::from_secs(60));

    // ── 13. the app restarting mid-import (watcher AND engine) ────────────────────────────────
    let r = (|| {
        let base = docs(&link).len();
        for i in 0..60 {
            write(&folder.join(format!("batch/b{i:02}.md")), &para("a large batch", 100 + i));
        }
        wait_until(Duration::from_secs(300), || docs(&link).keys().filter(|k| k.starts_with('b') && k.len() == 6).count() >= 15)?;
        // What a crash leaves: the index as it is on disk right now.
        let crashed = scratch.join("watch-state-crashed");
        copy_dir(&state, &crashed);
        let done_then = docs(&link).keys().filter(|k| k.starts_with('b') && k.len() == 6).count();
        // read the crashed index NOW: the restarted watcher below rewrites it in place
        let indexed: HashSet<String> = std::fs::read_dir(crashed.join("index")).ok().and_then(|mut r| r.next())
            .and_then(|e| std::fs::read(e.ok()?.path()).ok())
            .and_then(|b| serde_json::from_slice::<HashMap<String, IndexEntry>>(&b).ok())
            .map(|m| m.into_keys().filter(|k| k.contains("/batch/")).collect()).unwrap_or_default();
        run.watcher.shutdown();
        engine.kill();
        println!("    … app killed with {done_then}/60 of the batch added; restarting");
        let t = Instant::now();
        engine = Engine::start(&scratch, &folder);
        let link2 = engine.link();
        let run2 = start_watcher(&crashed, engine.link(), Arc::new(AtomicU64::new(0)), Arc::default());
        wait_until(Duration::from_secs(600), || docs(&link2).len() == base + 60)?;
        run2.idle(Duration::from_secs(120))?;
        let in_index = indexed.len();
        let log2 = lock(&run2.log).clone();
        let reread = log2.iter().filter(|a| matches!(a.kind, "ingested" | "unchanged") && indexed.contains(&a.path)).count();
        if reread != 0 { return Err(format!("{reread} files already in the index were sent again")); }
        let batch = |kind: &str| log2.iter().filter(|a| a.kind == kind && a.path.contains("/batch/")).count();
        let (added, unchanged) = (batch("ingested"), batch("unchanged"));
        let rows = import_paths(&link2);
        let dup = rows.iter().filter(|(_, n)| **n > 1).count();
        let total = t.elapsed();
        run2.watcher.shutdown();
        if dup != 0 { return Err(format!("{dup} files have more than one import row")); }
        let d = docs(&link2);
        let v2 = d.iter().filter(|(k, v)| k.starts_with('b') && k.len() == 6 && **v != 1).count();
        if v2 != 0 { return Err(format!("{v2} batch documents got a second version across the restart")); }
        if in_index + added + unchanged != 60 && added + in_index < 60 {
            return Err(format!("accounting: {in_index} indexed + {added} added + {unchanged} unchanged"));
        }
        Ok(format!("{done_then}/60 added at the kill ({in_index} of them in the on-disk index, which lags by <=1 s); after \
                    restart all 60 present in {:.1}s: {added} added, {unchanged} re-sent and answered 'unchanged' \
                    (no new version), none of the indexed ones sent again; one import row per file", total.as_secs_f32()))
    })();
    record("restart mid-import (app + engine killed)", r);

    let failed: Vec<&String> = results.iter().filter(|r| r.1.is_err()).map(|r| &r.0).collect();
    println!("── {} scenarios, {} failed {:?}; engine log: {}", results.len(), failed.len(), failed, scratch.join("engine.log").display());
    assert!(failed.is_empty());
}

fn copy_dir(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap().flatten() {
        let p = e.path();
        if p.is_dir() {
            copy_dir(&p, &to.join(e.file_name()));
        } else {
            // a file renamed away meanwhile (the index's atomic `.tmp`) is simply not copied
            let _ = std::fs::copy(&p, to.join(e.file_name()));
        }
    }
}
