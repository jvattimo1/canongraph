// Tests for the watcher core — against REAL files, REAL FSEvents and real timing, with an
// in-memory engine that implements the same HTTP contract as canongraph/sources.py +
// /v1/ingest_file (tests/test_sources.py pins the Python side of that contract).

use super::*;
use std::sync::atomic::AtomicUsize;

static NEXT: AtomicUsize = AtomicUsize::new(0);

/// A temp dir; `.1` = owned (deleted on drop). A borrowed one names a dir another Tmp owns.
struct Tmp(PathBuf, bool);

impl Tmp {
    fn new(tag: &str) -> Tmp {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("cg-watch-{tag}-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        Tmp(std::fs::canonicalize(&dir).unwrap(), true)
    }
    fn borrowed(p: &Path) -> Tmp {
        Tmp(p.to_path_buf(), false)
    }
    fn p(&self, rel: &str) -> PathBuf {
        self.0.join(rel)
    }
    fn write(&self, rel: &str, body: &str) -> PathBuf {
        let p = self.p(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(&p, body).unwrap();
        p
    }
}

impl Drop for Tmp {
    fn drop(&mut self) {
        if self.1 {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
}

// ── the fake engine ─────────────────────────────────────────────────────────────────────────

#[derive(Default)]
struct FakeState {
    /// doc_id -> sha of its current version
    docs: HashMap<String, String>,
    /// doc_id -> (path, state)
    sources: HashMap<String, (String, String)>,
    ingests: Vec<(String, String)>, // (path, doc_id)
    down: bool,
    unknown_memory: bool,
    calls: usize,
    /// cg33: file names the engine FAILS on (500), and names it declines ("not added").
    fail_500: HashSet<String>,
    decline: HashSet<String>,
    /// cg33: ingest_file calls per file name
    tries: HashMap<String, usize>,
    /// cg33f: /sources/resolve calls per file name (each one means the file was HASHED — read).
    resolves: HashMap<String, usize>,
    /// cg33f: how long one ingest takes (a slow engine, to stop an import half-way).
    delay: Duration,
    /// cg33f: file name -> how many more times the engine answers a TRANSIENT failure for it.
    transient: HashMap<String, usize>,
    /// cg360: what every resolve call carried about a reconnected folder, by file name.
    resolve_log: Vec<ResolveCall>,
    /// cg360: record calls refused with 409 source_elsewhere.
    refused_records: usize,
    /// cg360: when set, record answers this 404 reason (the memory is gone) instead of working.
    record_404: Option<String>,
    /// cg360: how many more record calls answer 409 memory_in_use (the project busy).
    record_busy: usize,
}

#[derive(Clone, Debug)]
struct ResolveCall {
    name: String,
    was_roots: Vec<String>,
    root: Option<String>,
    watch_id: Option<String>,
}

#[derive(Default, Clone)]
struct Fake(Arc<Mutex<FakeState>>);

fn query_all(pq: &str, key: &str) -> Vec<String> {
    let q = pq.split_once('?').map(|x| x.1).unwrap_or("");
    url::form_urlencoded::parse(q.as_bytes()).filter(|(k, _)| k == key).map(|(_, v)| v.into_owned()).collect()
}

fn query(pq: &str) -> HashMap<String, String> {
    let q = pq.split_once('?').map(|x| x.1).unwrap_or("");
    url::form_urlencoded::parse(q.as_bytes()).into_owned().collect()
}

impl EngineLink for Fake {
    fn get(&self, pq: &str) -> Result<Value, EngineErr> {
        let mut s = lock(&self.0);
        s.calls += 1;
        if s.down {
            return Err(EngineErr::Unavailable("engine starting".into()));
        }
        if pq.starts_with("/api/v1/sources/formats") {
            return Ok(json!({"extensions": [".md", ".txt", ".pdf", ".xlsx", ".png"]}));
        }
        if pq.starts_with("/api/v1/sources/resolve") {
            if s.unknown_memory {
                return Err(EngineErr::Http { status: 404, body: json!({"reason": "unknown_memory"}) });
            }
            let q = query(pq);
            let (sha, path) = (q["sha256"].clone(), q["path"].clone());
            let fname = Path::new(&path).file_name().unwrap().to_string_lossy().into_owned();
            *s.resolves.entry(fname).or_insert(0) += 1;
            if let Some((d, _)) = s.sources.iter().find(|(_, (p, _))| *p == path) {
                return Ok(json!({"doc_id": d, "why": "same_path"}));
            }
            let was_roots = query_all(pq, "was_root");
            let root = q.get("root").cloned();
            let rel = q.get("rel").cloned().unwrap_or_default();
            let name0 = Path::new(&path).file_name().unwrap().to_string_lossy().into_owned();
            s.resolve_log.push(ResolveCall { name: name0, was_roots: was_roots.clone(), root: root.clone(), watch_id: q.get("watch_id").cloned() });
            // The real engine's rules (canongraph/sources.py `resolve`), without the per-watch scoping.
            for w in was_roots.iter().filter(|w| Path::new(w.as_str()).is_absolute() && !rel.is_empty()) {
                let was = format!("{}/{}", w.trim_end_matches('/'), rel);
                if was == path || std::fs::symlink_metadata(&was).is_ok() {
                    continue;
                }
                if let Some((d, _)) = s.sources.iter().find(|(d, (p, _))| *p == was && s.docs.contains_key(*d)) {
                    return Ok(json!({"doc_id": d, "why": "moved", "previous_path": was}));
                }
            }
            let live = |row_path: &str| -> bool {
                if Path::new(row_path).exists() {
                    return true;
                }
                let Some(root) = root.as_ref() else { return false };
                for w in &was_roots {
                    if let Some(rest) = row_path.strip_prefix(&format!("{}/", w.trim_end_matches('/'))) {
                        let t = format!("{}/{}", root.trim_end_matches('/'), rest);
                        return t != path && std::fs::symlink_metadata(&t).is_ok();
                    }
                }
                false
            };
            let mut same: Vec<&String> = s.docs.iter().filter(|(_, h)| **h == sha).map(|(d, _)| d).collect();
            same.sort();
            for d in &same {
                if let Some((p, st)) = s.sources.get(*d) {
                    if (st == "missing" || !Path::new(p).exists()) && !live(p) {
                        return Ok(json!({"doc_id": d, "why": "moved", "previous_path": p}));
                    }
                }
            }
            if let Some(d) = same.first() {
                return Ok(json!({"doc_id": d, "why": "duplicate", "source_path": s.sources.get(*d).map(|x| x.0.clone())}));
            }
            let name = Path::new(&path).file_name().unwrap().to_string_lossy().into_owned();
            if s.docs.contains_key(&name) {
                if let Some((owner, _)) = s.sources.get(&name) {
                    if *owner != path && live(owner) {
                        let alt = if rel.is_empty() { path.clone() } else { rel.clone() };
                        return Ok(json!({"doc_id": alt, "why": "name_taken", "taken_by": owner}));
                    }
                }
            }
            return Ok(json!({"doc_id": name, "why": "new"}));
        }
        Err(EngineErr::Http { status: 404, body: json!({"error": "no route"}) })
    }

    fn post(&self, path: &str, body: Value) -> Result<Value, EngineErr> {
        if path == "/api/v1/ingest_file" {
            let d = lock(&self.0).delay;
            std::thread::sleep(d);
        }
        let mut s = lock(&self.0);
        s.calls += 1;
        if s.down {
            return Err(EngineErr::Unavailable("engine starting".into()));
        }
        match path {
            "/api/v1/ingest_file" => {
                let p = body["path"].as_str().unwrap().to_string();
                let doc = body["doc_id"].as_str().unwrap().to_string();
                assert_eq!(body["profile"], "work", "the watch's memory must ride along");
                let name = Path::new(&p).file_name().unwrap().to_string_lossy().into_owned();
                *s.tries.entry(name.clone()).or_insert(0) += 1;
                if s.fail_500.contains(&name) {
                    return Err(EngineErr::Http { status: 500, body: json!({"error": "BadZipFile: Bad CRC-32"}) });
                }
                if let Some(n) = s.transient.get_mut(&name) {
                    if *n > 0 {
                        *n -= 1;
                        return Ok(json!({"doc_id": doc, "extracted": false, "stored": false,
                                         "reason": "the project is busy", "reason_code": "engine_busy",
                                         "retry_after_s": 0}));
                    }
                }
                if s.decline.contains(&name) {
                    return Ok(json!({"doc_id": doc, "extracted": false, "stored": false,
                                     "reason": "the file is damaged", "reason_code": "damaged"}));
                }
                if p.ends_with(".xlsx") && std::fs::read(&p).unwrap_or_default().is_empty() {
                    return Ok(json!({"extracted": false, "stored": false, "reason": "empty"}));
                }
                let sha = sha256_file(Path::new(&p)).unwrap();
                let unchanged = s.docs.get(&doc) == Some(&sha);
                s.docs.insert(doc.clone(), sha);
                s.ingests.push((p, doc.clone()));
                Ok(json!({"doc_id": doc, "extracted": true, "unchanged": unchanged}))
            }
            "/api/v1/sources/record" => {
                if let Some(r) = s.record_404.clone() {
                    return Err(EngineErr::Http { status: 404, body: json!({"reason": r}) });
                }
                if s.record_busy > 0 {
                    s.record_busy -= 1;
                    return Err(EngineErr::Http { status: 409, body: json!({"reason": "memory_in_use"}) });
                }
                let doc = body["doc_id"].as_str().unwrap().to_string();
                if !s.docs.contains_key(&doc) {
                    return Err(EngineErr::Http { status: 404, body: json!({"reason": "unknown_document"}) });
                }
                if let Some(ep) = body.get("expect_paths").and_then(|v| v.as_array()) {
                    let here = body["path"].as_str().unwrap();
                    let ok = match s.sources.get(&doc) {
                        Some((p, _)) => p == here || ep.iter().any(|e| e.as_str() == Some(p.as_str())),
                        None => false,
                    };
                    if !ok {
                        s.refused_records += 1;
                        return Err(EngineErr::Http { status: 409, body: json!({"reason": "source_elsewhere"}) });
                    }
                }
                s.sources.insert(doc, (body["path"].as_str().unwrap().into(), body["state"].as_str().unwrap().into()));
                Ok(json!({"ok": true}))
            }
            _ => Err(EngineErr::Http { status: 404, body: json!({"error": "no route"}) }),
        }
    }
}

fn fast() -> Tuning {
    Tuning {
        debounce: Duration::from_millis(150),
        stable_window: Duration::from_millis(120),
        tick: Duration::from_millis(30),
        recheck: Duration::from_millis(200),
        retry: Duration::from_millis(150),
        max_files: DEFAULT_MAX_FILES,
        rescan_every: Duration::from_secs(3600),
    }
}

struct Rig {
    fake: Fake,
    log: Arc<Mutex<Vec<Activity>>>,
    _state: Tmp,
    watcher: Arc<Watcher>,
}

impl Rig {
    fn new() -> Rig {
        Rig::with(Fake::default(), Tmp::new("state"), |_| {})
    }

    fn with(fake: Fake, state: Tmp, setup: impl FnOnce(&mut Core)) -> Rig {
        Rig::tuned(fake, state, fast(), setup)
    }

    fn tuned(fake: Fake, state: Tmp, tuning: Tuning, setup: impl FnOnce(&mut Core)) -> Rig {
        let log: Arc<Mutex<Vec<Activity>>> = Arc::default();
        let l2 = log.clone();
        let sink: Sink = Arc::new(move |a: &Activity| lock(&l2).push(a.clone()));
        let mut core = Core::new(state.0.clone(), tuning, Arc::new(fake.clone()), sink);
        setup(&mut core);
        let watcher = Watcher::start(core);
        Rig { fake, log, _state: state, watcher }
    }

    fn add(&self, dir: &Path) -> String {
        self.watcher.add(dir, "work", WatchKind::Folder).unwrap().spec.id
    }

    /// Wait until `pred` holds over the fake engine + activity, or fail with what we saw.
    fn wait(&self, what: &str, pred: impl Fn(&FakeState, &[Activity]) -> bool) {
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            {
                let s = lock(&self.fake.0);
                let log = lock(&self.log);
                if pred(&s, &log) {
                    return;
                }
            }
            std::thread::sleep(Duration::from_millis(40));
        }
        let s = lock(&self.fake.0);
        panic!("timed out waiting for {what}\n ingests={:?}\n sources={:?}\n activity={:#?}",
               s.ingests, s.sources, lock(&self.log).iter().map(|a| (a.kind, a.path.clone(), a.reason.clone())).collect::<Vec<_>>());
    }

    fn settle(&self) {
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            if lock(&self.watcher.core).idle() {
                std::thread::sleep(Duration::from_millis(300));
                if lock(&self.watcher.core).idle() {
                    return;
                }
            }
            std::thread::sleep(Duration::from_millis(40));
        }
        panic!("the watcher never went idle");
    }

    fn view(&self, id: &str) -> WatchView {
        lock(&self.watcher.core).view(id).unwrap()
    }

    /// Wait until the watch's status satisfies `pred`.
    fn wait_view(&self, id: &str, what: &str, pred: impl Fn(&WatchView) -> bool) {
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            if pred(&self.view(id)) {
                return;
            }
            std::thread::sleep(Duration::from_millis(40));
        }
        panic!("timed out waiting for {what}: {:#?}", self.view(id).status);
    }

    fn ingested_names(&self) -> Vec<String> {
        let mut v: Vec<String> = lock(&self.fake.0).ingests.iter()
            .map(|(p, _)| Path::new(p).file_name().unwrap().to_string_lossy().into_owned()).collect();
        v.sort();
        v
    }
}

impl Drop for Rig {
    fn drop(&mut self) {
        self.watcher.shutdown();
    }
}

fn kinds(log: &[Activity], kind: &str) -> Vec<String> {
    log.iter().filter(|a| a.kind == kind).map(|a| Path::new(&a.path).file_name().unwrap().to_string_lossy().into_owned()).collect()
}

// ── pure pieces ─────────────────────────────────────────────────────────────────────────────

#[test]
fn partial_downloads_lock_and_swap_files_are_never_documents() {
    for name in ["report.pdf.crdownload", "big.zip.part", "x.download", "~$Budget.xlsx", ".~lock.a.odt#",
                 ".DS_Store", "notes.md.swp", "notes.md~", "#notes.md#", "Thumbs.db", "a.tmp", "Doc.pdf.icloud"] {
        assert!(transient_name(name), "{name} should be ignored");
    }
    for name in ["report.pdf", "Q3 Budget.xlsx", "notes.md", "part-1.md", "download-guide.pdf"] {
        assert!(!transient_name(name), "{name} is a real document");
    }
}

#[test]
fn the_filter_skips_hidden_build_and_dependency_folders_and_honours_canongraphignore() {
    let t = Tmp::new("filter");
    std::fs::write(t.p(".canongraphignore"), "*.log\nprivate/\n!private/keep.md\n").unwrap();
    let f = Filter::new(&t.0);
    let r = |rel: &str, dir: bool| f.reason(&t.p(rel), dir);
    assert_eq!(r("node_modules/lodash/README.md", false), Some("ignored_folder"));
    assert_eq!(r("node_modules", true), Some("ignored_folder"));
    assert_eq!(r(".git/HEAD", false), Some("hidden"));
    assert_eq!(r("app/build/out.md", false), Some("ignored_folder"));
    assert_eq!(r("notes/.secret.md", false), Some("hidden"));
    assert_eq!(r("dl/report.pdf.crdownload", false), Some("partial_or_temporary"));
    assert_eq!(r("server.log", false), Some("canongraphignore"));
    assert_eq!(r("private/plan.md", false), Some("canongraphignore"));
    assert_eq!(r("notes/plan.md", false), None);
    // A FILE named like an ignored folder is still a document.
    assert_eq!(r("notes/build", false), None);
}

#[test]
fn the_dataless_flag_is_the_icloud_placeholder_bit() {
    assert!(is_dataless_flags(SF_DATALESS));
    assert!(is_dataless_flags(SF_DATALESS | 0x20));
    assert!(!is_dataless_flags(0));
    assert!(!is_dataless_flags(0x20)); // UF_COMPRESSED etc. are not "not on disk"
    // An ordinary local file is not a placeholder.
    let t = Tmp::new("flags");
    let f = t.write("a.md", "x");
    assert!(!is_dataless(&std::fs::symlink_metadata(f).unwrap()));
}

#[test]
fn a_watch_root_is_a_project_folder_never_home_hidden_or_library() {
    let home = Tmp::new("home");
    for d in ["Projects/X", ".ssh", "Library/Caches", "Library/CloudStorage/GoogleDrive-a/My Drive",
              "Library/Mobile Documents/com~apple~CloudDocs/Work"] {
        std::fs::create_dir_all(home.p(d)).unwrap();
    }
    let ok = |rel: &str| validate_watch_root(&home.p(rel), &home.0);
    assert!(ok("Projects/X").is_ok());
    assert!(ok("Library/CloudStorage/GoogleDrive-a/My Drive").is_ok(), "Google Drive must be watchable");
    assert!(ok("Library/Mobile Documents/com~apple~CloudDocs/Work").is_ok(), "iCloud Drive must be watchable");
    assert!(validate_watch_root(&home.0, &home.0).unwrap_err().contains("whole home"));
    assert!(validate_watch_root(Path::new("/"), &home.0).is_err());
    assert!(ok(".ssh").unwrap_err().contains("hidden"));
    assert!(ok("Library/Caches").unwrap_err().contains("Library"));
    assert!(ok("Projects/nope").is_err());
    let outside = Tmp::new("outside");
    assert!(validate_watch_root(&outside.0, &home.0).unwrap_err().contains("home folder"));
}

#[test]
fn inbox_folder_names_are_safe() {
    assert_eq!(inbox_folder_name("Harbor Diligence"), "Harbor Diligence");
    assert_eq!(inbox_folder_name("a/b:c"), "a-b-c");
    assert_eq!(inbox_folder_name("..hidden"), "hidden");
    assert_eq!(inbox_folder_name("  "), "memory");
}

// ── the pipeline, end to end ────────────────────────────────────────────────────────────────

#[test]
fn an_initial_scan_ingests_documents_and_nothing_else() {
    let rig = Rig::new();
    let dir = Tmp::new("scan");
    dir.write("brief.md", "Acme brief");
    dir.write("q3/board.pdf", "%PDF-fake");
    dir.write("report.pdf.crdownload", "half a download");
    dir.write("node_modules/pkg/README.md", "not yours");
    dir.write(".git/config", "[core]");
    dir.write("~$Budget.xlsx", "lock");
    dir.write("photo.raw", "unsupported");
    rig.add(&dir.0);
    rig.wait("two ingests", |s, _| s.ingests.len() == 2);
    rig.settle();
    assert_eq!(rig.ingested_names(), vec!["board.pdf", "brief.md"]);
    let s = lock(&rig.fake.0);
    assert_eq!(s.sources["brief.md"], (dir.p("brief.md").to_string_lossy().into_owned(), "present".into()));
}

/// cg33: an unknown type in a watched folder is REPORTED (counted per extension, named), never
/// silently dropped — and still never sent to the engine. Deliberate break (applied, seen to fail,
/// reverted): counting every unreadable file under ".bin" instead of its own extension.
#[test]
fn unreadable_files_are_listed_not_silently_counted() {
    let dir = Tmp::new("unsupported");
    dir.write("brief.md", "Acme brief");
    dir.write("notes/page.loop", "loop");
    dir.write("odd.3f2a9c1e-77b0", "uuid-ish");
    dir.write("raw/a.xyz", "x");
    dir.write("raw/b.xyz", "x");
    dir.write("mail.eml", "From: a@b.c\n\nhi");
    let exts: HashSet<String> = FALLBACK_EXTENSIONS.iter().map(|e| e.to_string()).collect();
    let r = scan(&dir.0, &Filter::new(&dir.0), &exts);
    assert_eq!(r.eligible, 2, "brief.md and mail.eml are readable");
    assert_eq!(r.unsupported, 4);
    assert_eq!(r.unsupported_exts.get(".xyz"), Some(&2));
    assert_eq!(r.unsupported_exts.get(".loop"), Some(&1));
    let line = unsupported_summary(&r);
    assert!(line.contains(".loop ×1") && line.contains(".xyz ×2"), "{line}");
    assert!(line.contains("notes/page.loop") && line.contains("raw/a.xyz"), "{line}");
    assert!(!r.files.iter().any(|f| f.to_string_lossy().ends_with(".xyz")), "never ingested");
    let none = scan(&dir.0, &Filter::new(&dir.0), &HashSet::from([".md".to_string(), ".loop".into(),
        ".xyz".into(), ".eml".into(), ".3f2a9c1e-77b0".into()]));
    assert_eq!(unsupported_summary(&none), "");
}

#[test]
fn a_file_is_not_read_until_it_stops_changing() {
    // A download or export lands in pieces. Reading it mid-write would ingest a truncated
    // document — the watcher must wait until two looks a window apart agree.
    //
    // (Event-driven: every write re-arms the debounce. The two-look check itself is isolated,
    // with no FSEvents at all, in `the_stable_check_needs_two_equal_looks_without_any_events`.)
    // cg33f: debounce/window wider than `fast()` so a loaded machine running the whole suite does
    // not stall the writer past them (it flaked at 150/120 ms); the writes stay 60 ms apart.
    let tuning = Tuning { debounce: Duration::from_millis(600), stable_window: Duration::from_millis(400), ..fast() };
    let rig = Rig::tuned(Fake::default(), Tmp::new("state"), tuning, |_| {});
    let dir = Tmp::new("stable");
    rig.add(&dir.0);
    let p = dir.p("growing.md");
    let mut body = String::new();
    for i in 0..8 {
        body.push_str(&format!("chunk {i}\n"));
        std::fs::write(&p, &body).unwrap();
        std::thread::sleep(Duration::from_millis(60)); // faster than the stable window
    }
    rig.wait("one ingest of the finished file", |s, _| !s.ingests.is_empty());
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.ingests.len(), 1, "ingested mid-write: {:?}", s.ingests);
    assert_eq!(s.docs["growing.md"], sha256_file(&p).unwrap(), "the ingested bytes are the final bytes");
}

#[test]
fn a_rename_keeps_the_document_and_moves_its_path() {
    let rig = Rig::new();
    let dir = Tmp::new("rename");
    let a = dir.write("draft.md", "Maria Jensen appointed CFO");
    rig.add(&dir.0);
    rig.wait("the first ingest", |s, _| s.ingests.len() == 1);
    rig.settle();
    let b = dir.p("final.md");
    std::fs::rename(&a, &b).unwrap();
    rig.wait("a move", |_, log| !kinds(log, "moved").is_empty());
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.docs.len(), 1, "a rename must not create a second document: {:?}", s.docs);
    assert_eq!(s.sources["draft.md"].0, b.to_string_lossy());
    assert_eq!(s.sources["draft.md"].1, "present");
    let log = lock(&rig.log);
    assert!(kinds(&log, "missing").is_empty(), "a move is not a deletion: {log:#?}");
}

#[test]
fn a_deleted_file_is_archived_never_forgotten() {
    let rig = Rig::new();
    let dir = Tmp::new("delete");
    let f = dir.write("minutes.md", "The board met in Rotterdam");
    rig.add(&dir.0);
    rig.wait("ingest", |s, _| s.ingests.len() == 1);
    rig.settle();
    std::fs::remove_file(&f).unwrap();
    rig.wait("missing", |s, _| s.sources.get("minutes.md").map(|x| x.1 == "missing").unwrap_or(false));
    let s = lock(&rig.fake.0);
    assert!(s.docs.contains_key("minutes.md"), "the document must survive its file");
    drop(s);
    let views = lock(&rig.watcher.core).views();
    assert_eq!(views[0].status.missing, 1);
}

#[test]
fn an_edit_is_reingested_and_a_touch_is_not() {
    let rig = Rig::new();
    let dir = Tmp::new("edit");
    let f = dir.write("plan.md", "v1");
    rig.add(&dir.0);
    rig.wait("ingest", |s, _| s.ingests.len() == 1);
    rig.settle();
    // Same bytes, new mtime: nothing to do.
    std::fs::write(&f, "v1").unwrap();
    std::thread::sleep(Duration::from_millis(600));
    rig.settle();
    assert_eq!(lock(&rig.fake.0).ingests.len(), 1, "an unchanged save was re-ingested");
    std::fs::write(&f, "v2 with more words").unwrap();
    rig.wait("the edit", |s, _| s.ingests.len() == 2);
    assert_eq!(lock(&rig.fake.0).ingests[1].1, "plan.md");
}

#[test]
fn a_huge_folder_asks_before_it_is_ingested() {
    // DELIBERATE-BREAK (applied, failed, restored): replacing `result.eligible > limit` with
    // `false` in `rescan` — all twelve are ingested at once and the "nothing past the cap"
    // assertion fails.
    let log: Arc<Mutex<Vec<Activity>>> = Arc::default();
    let l2 = log.clone();
    let fake = Fake::default();
    let state = Tmp::new("state");
    let tuning = Tuning { max_files: 5, ..fast() };
    let core = Core::new(state.0.clone(), tuning, Arc::new(fake.clone()),
                         Arc::new(move |a: &Activity| lock(&l2).push(a.clone())));
    let watcher = Watcher::start(core);
    let dir = Tmp::new("cap");
    for i in 0..12 {
        dir.write(&format!("memo{i:02}.md"), &format!("memo {i}"));
    }
    let id = watcher.add(&dir.0, "work", WatchKind::Folder).unwrap().spec.id;
    let v = lock(&watcher.core).view(&id).unwrap();
    assert_eq!(v.status.state, "over_cap");
    assert_eq!(v.status.found, 12);
    assert!(lock(&log).iter().any(|a| a.kind == "cap_exceeded"));
    // A new file arriving while the prompt is open is not ingested either.
    dir.write("memo99.md", "late");
    std::thread::sleep(Duration::from_millis(600));
    assert!(lock(&fake.0).ingests.is_empty(), "ingested past the cap: {:?}", lock(&fake.0).ingests);
    // The user answers "watch it anyway".
    lock(&watcher.core).set_limits(&id, Some(true), None).unwrap();
    let deadline = Instant::now() + Duration::from_secs(12);
    while lock(&fake.0).ingests.len() < 13 && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(40));
    }
    assert_eq!(lock(&fake.0).ingests.len(), 13);
    watcher.shutdown();
}

#[test]
fn a_file_over_the_size_cap_is_skipped_with_a_reason() {
    let rig = Rig::new();
    let dir = Tmp::new("big");
    dir.write("big.md", &"x".repeat(2 * 1024 * 1024));
    dir.write("small.md", "tiny");
    let id = {
        let mut c = lock(&rig.watcher.core);
        let v = c.add(&dir.0, "work", WatchKind::Folder).unwrap();
        c.watches.get_mut(&v.spec.id).unwrap().spec.max_file_mb = 1;
        v.spec.id
    };
    rig.wait("the small one, and the big one skipped", |s, log| {
        s.ingests.len() == 1 && log.iter().any(|a| a.reason.as_deref() == Some("too_large"))
    });
    assert_eq!(rig.ingested_names(), vec!["small.md"]);
    let v = lock(&rig.watcher.core).view(&id).unwrap();
    assert_eq!(v.status.too_large.len(), 1);
    // Raising the limit brings it in.
    lock(&rig.watcher.core).set_limits(&id, None, Some(5)).unwrap();
    rig.wait("the big one", |s, _| s.ingests.len() == 2);
}

#[test]
fn a_cloud_placeholder_is_waited_for_never_read() {
    // DELIBERATE-BREAK (applied, failed, restored): removing the `self.dataless(path, &meta)`
    // branch in `check_due` — the placeholder is hashed and ingested at once (i.e. we would
    // have forced iCloud to download it) and the "no ingest while dataless" assertion fails.
    let placeholder: Arc<Mutex<HashSet<PathBuf>>> = Arc::default();
    let ph = placeholder.clone();
    let rig = Rig::with(Fake::default(), Tmp::new("state"), move |c| {
        c.dataless_override = Some(Arc::new(move |p: &Path| lock(&ph).contains(p)));
    });
    let dir = Tmp::new("icloud");
    let f = dir.write("Contract.pdf", "%PDF signed");
    lock(&placeholder).insert(f.clone());
    rig.add(&dir.0);
    rig.wait("waiting_download", |_, log| log.iter().any(|a| a.kind == "waiting_download"));
    std::thread::sleep(Duration::from_millis(500));
    assert!(lock(&rig.fake.0).ingests.is_empty(), "a dataless file was read");
    // The user opens it in Finder; iCloud materialises it.
    lock(&placeholder).clear();
    rig.wait("ingest once downloaded", |s, _| s.ingests.len() == 1);
}

#[test]
fn a_file_evicted_to_the_cloud_after_it_was_read_is_left_alone() {
    // "Optimize Mac Storage" turns an already-ingested file into a placeholder. Nothing changed:
    // no "waiting for download", no re-read (which would pull it back down).
    //
    // DELIBERATE-BREAK (applied, failed, restored): disabling the index-match early return in
    // `check_due`'s dataless branch — "waiting_download" is emitted for the evicted file.
    let placeholder: Arc<Mutex<HashSet<PathBuf>>> = Arc::default();
    let ph = placeholder.clone();
    let rig = Rig::with(Fake::default(), Tmp::new("state"), move |c| {
        c.dataless_override = Some(Arc::new(move |p: &Path| lock(&ph).contains(p)));
    });
    let dir = Tmp::new("evict");
    let f = dir.write("Annual report.pdf", "%PDF annual");
    rig.add(&dir.0);
    rig.wait("ingest", |s, _| s.ingests.len() == 1);
    rig.settle();
    lock(&placeholder).insert(f.clone());
    lock(&rig.watcher.core).on_event(&f); // the eviction's FSEvents notification
    std::thread::sleep(Duration::from_millis(700));
    rig.settle();
    assert!(!lock(&rig.log).iter().any(|a| a.kind == "waiting_download"), "an evicted, unchanged file was reported");
    assert_eq!(lock(&rig.fake.0).ingests.len(), 1);
}

#[test]
fn an_engine_that_is_not_up_yet_is_retried_not_dropped() {
    let fake = Fake::default();
    lock(&fake.0).down = true;
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("down");
    dir.write("a.md", "alpha");
    rig.add(&dir.0);
    std::thread::sleep(Duration::from_millis(600));
    assert!(lock(&rig.fake.0).ingests.is_empty());
    lock(&rig.fake.0).down = false;
    rig.wait("the retried ingest", |s, _| s.ingests.len() == 1);
}

#[test]
fn a_watch_whose_memory_is_gone_stops_and_says_so() {
    let fake = Fake::default();
    lock(&fake.0).unknown_memory = true;
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("gone-memory");
    dir.write("a.md", "alpha");
    let id = rig.add(&dir.0);
    rig.wait("the error", |_, log| log.iter().any(|a| a.reason.as_deref() == Some("unknown_memory")));
    let v = lock(&rig.watcher.core).view(&id).unwrap();
    assert!(v.spec.paused && v.status.state == "error");
}

#[test]
fn a_restart_remembers_what_it_saw_and_notices_what_vanished_meanwhile() {
    let fake = Fake::default();
    let state = Tmp::new("state");
    let dir = Tmp::new("restart");
    dir.write("keep.md", "keep me");
    let gone = dir.write("gone.md", "delete me while closed");
    {
        let rig = Rig::with(fake.clone(), Tmp::borrowed(&state.0), |_| {});
        rig.add(&dir.0);
        rig.wait("both", |s, _| s.ingests.len() == 2);
        rig.settle();
        rig.watcher.shutdown();
    }
    std::fs::remove_file(&gone).unwrap();
    let calls_before = lock(&fake.0).ingests.len();
    let rig = Rig::with(fake.clone(), state, |_| {});
    rig.wait("gone.md archived", |s, _| s.sources.get("gone.md").map(|x| x.1 == "missing").unwrap_or(false));
    rig.settle();
    assert_eq!(lock(&fake.0).ingests.len(), calls_before, "an unchanged file was re-read after restart");
}

#[test]
fn a_folder_moved_in_is_walked() {
    let rig = Rig::new();
    let dir = Tmp::new("dirmove");
    rig.add(&dir.0);
    rig.settle();
    let outside = Tmp::new("outside-src");
    std::fs::create_dir_all(outside.p("batch")).unwrap();
    std::fs::write(outside.p("batch/one.md"), "one").unwrap();
    std::fs::write(outside.p("batch/two.md"), "two").unwrap();
    std::fs::rename(outside.p("batch"), dir.p("batch")).unwrap();
    rig.wait("both files of the moved-in folder", |s, _| s.ingests.len() == 2);
}

#[test]
fn pausing_stops_ingest_and_resuming_catches_up() {
    let rig = Rig::new();
    let dir = Tmp::new("pause");
    let id = rig.add(&dir.0);
    rig.settle();
    lock(&rig.watcher.core).set_paused(&id, true).unwrap();
    dir.write("while-paused.md", "later");
    std::thread::sleep(Duration::from_millis(600));
    assert!(lock(&rig.fake.0).ingests.is_empty());
    lock(&rig.watcher.core).set_paused(&id, false).unwrap();
    rig.wait("caught up", |s, _| s.ingests.len() == 1);
}

#[test]
fn the_configuration_survives_a_restart() {
    let state = Tmp::new("state");
    let dir = Tmp::new("persist");
    {
        let rig = Rig::with(Fake::default(), Tmp::borrowed(&state.0), |_| {});
        let id = rig.add(&dir.0);
        lock(&rig.watcher.core).set_paused(&id, true).unwrap();
        lock(&rig.watcher.core).set_inbox(InboxPref { state: "declined".into(), root: None }).unwrap();
    }
    let core = Core::new(state.0.clone(), fast(), Arc::new(Fake::default()), Arc::new(|_: &Activity| {}));
    let specs = core.specs();
    assert_eq!(specs.len(), 1);
    assert!(specs[0].paused && specs[0].path == dir.0.to_string_lossy());
    assert_eq!(core.inbox().state, "declined");
}

#[test]
fn one_memory_cannot_watch_overlapping_folders() {
    let rig = Rig::new();
    let dir = Tmp::new("overlap");
    std::fs::create_dir_all(dir.p("sub")).unwrap();
    rig.add(&dir.0);
    let err = rig.watcher.add(&dir.p("sub"), "work", WatchKind::Folder).unwrap_err();
    assert!(err.contains("overlaps"), "{err}");
    // Adding the same folder twice is idempotent, not a second watch.
    rig.add(&dir.0);
    assert_eq!(lock(&rig.watcher.core).specs().len(), 1);
}

#[test]
fn the_stable_check_needs_two_equal_looks_without_any_events() {
    // FSEvents is not a guarantee: events coalesce and lag under load, and a file found by the
    // initial SCAN has no event at all. So the size+mtime check must hold on its own. Driven
    // here through `Core` + `pump` with NO watcher attached, so nothing but the check stands
    // between a half-written file and the engine.
    //
    // DELIBERATE-BREAK (applied, failed, restored): `if false && p.last != Some(stat)` in
    // `check_due` — the first look counts as stable, "v1" is ingested at the first pump, and the
    // first assertion fails.
    let fake = Fake::default();
    let state = Tmp::new("state");
    let dir = Tmp::new("twolook");
    let f = dir.write("export.md", "v1 partial");
    let tuning = Tuning { stable_window: Duration::from_millis(200), ..fast() };
    let core = Mutex::new(Core::new(state.0.clone(), tuning, Arc::new(fake.clone()), Arc::new(|_: &Activity| {})));
    lock(&core).add(&dir.0, "work", WatchKind::Folder).unwrap(); // scan: pending, due now
    pump(&core); // first look
    assert!(lock(&fake.0).ingests.is_empty(), "read on the first look");
    std::fs::write(&f, "v2 partial, longer").unwrap(); // still being written…
    std::thread::sleep(Duration::from_millis(250));
    pump(&core); // second look: changed → re-armed, not read
    assert!(lock(&fake.0).ingests.is_empty(), "read while still changing");
    std::thread::sleep(Duration::from_millis(250));
    pump(&core); // third look: unchanged since the second → stable → read
    let s = lock(&fake.0);
    assert_eq!(s.ingests.len(), 1);
    assert_eq!(s.docs["export.md"], sha256_file(&f).unwrap(), "the FINAL bytes were ingested");
}

// ── against a REAL engine: see watch_e2e.rs (`real_engine_scenarios`, #[ignore]d) ───────────

// ── cg33: no retry storms ───────────────────────────────────────────────────────────────────

/// A file the engine DECLINES (damaged, unsupported) is attempted once — across any number of
/// rescans — and again only when it changes.
/// Deliberate break: `c.remember(id, &key, size, mtime, &sha, None)` removed from the
/// `extracted != true` branch of `ingest_one` -> tries == 6, this test fails.
#[test]
fn a_declined_file_is_attempted_once_across_rescans() {
    let fake = Fake::default();
    lock(&fake.0).decline.insert("broken.md".into());
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("declined");
    dir.write("broken.md", "corrupt bytes");
    dir.write("good.md", "fine");
    let id = rig.add(&dir.0);
    rig.wait("the first pass", |s, _| s.tries.get("broken.md") == Some(&1) && s.ingests.len() == 1);
    rig.settle();
    for _ in 0..5 {
        lock(&rig.watcher.core).rescan(&id);
        rig.settle();
    }
    assert_eq!(lock(&rig.fake.0).tries.get("broken.md"), Some(&1), "a declined, unchanged file was re-read");
    // a CHANGE is a new file: tried again
    std::thread::sleep(Duration::from_millis(20));
    dir.write("broken.md", "corrupt bytes, edited");
    rig.wait("the changed file", |s, _| s.tries.get("broken.md") == Some(&2));
}

/// A file the engine FAILS on (a 500 — the corrupt deck's old answer) is retried with back-off a
/// BOUNDED number of times, then left alone until it changes: never a storm.
/// Deliberate break: `retry_later(job, true)` -> `retry_later(job, false)` for 5xx -> the file is
/// retried without end and this test fails on the bound.
#[test]
fn a_file_the_engine_keeps_failing_on_is_retried_a_bounded_number_of_times() {
    let fake = Fake::default();
    lock(&fake.0).fail_500.insert("deck.md".into());
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("failing");
    dir.write("deck.md", "corrupt");
    let id = rig.add(&dir.0);
    rig.wait("the give-up", |_, log| log.iter().any(|a| a.reason.as_deref() == Some("engine_failed")));
    rig.settle();
    let tried = *lock(&rig.fake.0).tries.get("deck.md").unwrap();
    assert_eq!(tried as u32, MAX_ENGINE_FAILURES, "bounded attempts");
    for _ in 0..4 {
        lock(&rig.watcher.core).rescan(&id);
        rig.settle();
    }
    assert_eq!(*lock(&rig.fake.0).tries.get("deck.md").unwrap(), tried, "a rescan re-tried a given-up file");
}


// ── cg33f: folder connect + watch, every behaviour against real files and real FSEvents ─────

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

/// A folder renamed INSIDE the watch: every file in it keeps its document; nothing is reported
/// missing on the way.
///
/// DELIBERATE-BREAK (applied, failed, restored): `let proving = false;` in `check_due`'s GONE
/// branch — the old folder's deletion runs before the walked files are proven, every file is
/// archived ("missing") first, and the no-missing assertion fails.
#[test]
fn a_folder_renamed_inside_the_watch_keeps_every_document() {
    let rig = Rig::new();
    let dir = Tmp::new("dirrename");
    dir.write("q3/a.md", "alpha minutes");
    dir.write("q3/deep/b.md", "beta minutes");
    dir.write("c.md", "gamma");
    rig.add(&dir.0);
    rig.wait("three ingests", |s, _| s.ingests.len() == 3);
    rig.settle();
    std::fs::rename(dir.p("q3"), dir.p("2024-q3")).unwrap();
    let (a2, b2) = (dir.p("2024-q3/a.md").to_string_lossy().into_owned(), dir.p("2024-q3/deep/b.md").to_string_lossy().into_owned());
    rig.wait("both paths moved", |s, _| {
        s.sources.get("a.md").map(|x| x.0 == a2 && x.1 == "present").unwrap_or(false)
            && s.sources.get("b.md").map(|x| x.0 == b2 && x.1 == "present").unwrap_or(false)
    });
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.docs.len(), 3, "a folder rename must not mint documents: {:?}", s.docs);
    drop(s);
    let log = lock(&rig.log);
    assert!(kinds(&log, "missing").is_empty(), "a renamed folder's files were archived on the way: {:?}", kinds(&log, "missing"));
    assert_eq!(kinds(&log, "moved").len(), 2);
}

/// Nested folders at any depth are watched, and a file moved between them keeps its identity.
///
/// DELIBERATE-BREAK (applied, failed, restored): `RecursiveMode::NonRecursive` in `Streams::arm`
/// AND `check_due` returning at once for a directory — the deep file is never seen (timeout).
/// (NonRecursive alone still passed: the new top folder's event makes `check_due` walk it.)
#[test]
fn nested_folders_at_any_depth_are_watched_and_a_move_between_them_keeps_identity() {
    let rig = Rig::new();
    let dir = Tmp::new("nested");
    let id = rig.add(&dir.0);
    rig.settle();
    let deep = dir.write("a/b/c/d/e/deep.md", "five levels down");
    rig.wait("the deep file", |s, _| s.ingests.len() == 1);
    rig.settle();
    std::fs::create_dir_all(dir.p("x/y")).unwrap();
    let moved = dir.p("x/y/deep-renamed.md");
    std::fs::rename(&deep, &moved).unwrap();
    rig.wait("the move", |s, _| s.sources.get("deep.md").map(|x| x.0 == moved.to_string_lossy()).unwrap_or(false));
    rig.settle();
    assert_eq!(lock(&rig.fake.0).docs.len(), 1);
    assert_eq!(rig.view(&id).status.tracked, 1);
    assert!(kinds(&lock(&rig.log), "missing").is_empty());
}

/// Hidden files, Office lock files, editor swap files and a partial download arriving AFTER the
/// folder is watched are never read; the download, once finished and renamed, is added once.
#[test]
fn temp_and_hidden_files_arriving_later_are_ignored_and_a_finished_download_is_added_once() {
    let rig = Rig::new();
    let dir = Tmp::new("temps");
    rig.add(&dir.0);
    rig.settle();
    dir.write(".DS_Store", "finder");
    dir.write("~$Budget.xlsx", "owner lock");
    dir.write(".hidden.md", "secret");
    dir.write("notes.md.swp", "vim swap");
    dir.write(".cache/x.md", "inside a hidden folder");
    let part = dir.p("report.pdf.crdownload");
    let mut body = String::from("%PDF");
    for i in 0..4 {
        body.push_str(&format!(" chunk {i}"));
        std::fs::write(&part, &body).unwrap();
        std::thread::sleep(Duration::from_millis(80));
    }
    std::fs::rename(&part, dir.p("report.pdf")).unwrap();
    rig.wait("the finished download", |s, _| s.ingests.len() == 1);
    rig.settle();
    std::thread::sleep(Duration::from_millis(400));
    assert_eq!(rig.ingested_names(), vec!["report.pdf"]);
    let s = lock(&rig.fake.0);
    let mut read: Vec<&String> = s.resolves.keys().collect();
    read.sort();
    assert_eq!(read, vec!["report.pdf"], "something other than the finished download was hashed");
}

/// Many events for one file — an app saving in bursts — are one ingest of the final bytes.
///
/// Driven through `Core` (`on_event` exactly as the worker delivers FSEvents, then `pump`) with a
/// 3 s debounce, because under a loaded machine a writer thread can stall for over a second and a
/// file quiet that long IS stable — the FSEvents-timed version of this flaked for that reason. The
/// real-FSEvents burst is in watch_e2e.rs (40 saves -> one version, default timings).
///
/// DELIBERATE-BREAK (applied, failed, restored): the debounce (`due = now`, not `now + debounce`,
/// in `on_event`) AND the two-look stability check (`if false && p.last != Some(stat)`) both
/// disabled — files are read mid-burst and the once-per-file assertion fails. (Removing only the
/// stability check passed: the debounce alone holds a burst to one ingest.)
#[test]
fn a_burst_of_events_is_one_ingest_per_file() {
    let fake = Fake::default();
    let state = Tmp::new("state");
    let dir = Tmp::new("burst");
    let tuning = Tuning { debounce: Duration::from_millis(3000), stable_window: Duration::from_millis(300), ..fast() };
    let core = Mutex::new(Core::new(state.0.clone(), tuning, Arc::new(fake.clone()), Arc::new(|_: &Activity| {})));
    lock(&core).add(&dir.0, "work", WatchKind::Folder).unwrap();
    pump(&core);
    for round in 0..12 {
        for i in 0..5 {
            let p = dir.write(&format!("f{i}.md"), &format!("file {i} revision {round} {}", "x".repeat(round)));
            lock(&core).on_event(&p);
            lock(&core).on_event(&p); // FSEvents reports a save as several events
        }
        pump(&core);
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(lock(&fake.0).ingests.is_empty(), "read mid-burst");
    std::thread::sleep(Duration::from_millis(3100));
    pump(&core); // first look
    std::thread::sleep(Duration::from_millis(350));
    pump(&core); // second look: stable -> read
    std::thread::sleep(Duration::from_millis(350));
    pump(&core);
    let s = lock(&fake.0);
    assert_eq!(s.ingests.len(), 5, "a burst was ingested more than once per file: {:?}", s.ingests);
    for i in 0..5 {
        assert_eq!(s.docs[&format!("f{i}.md")], sha256_file(&dir.p(&format!("f{i}.md"))).unwrap(), "not the final bytes");
    }
}

/// A cloud placeholder (SF_DATALESS) is waited for — never read, never retried, never reported
/// twice — across event storms, rechecks and periodic rescans: no failure loop.
///
/// DELIBERATE-BREAK (applied, failed, restored): dropping the `busy` skip in `rescan_with` AND the
/// `is_none()` guard on the `waiting_download` emit — every periodic rescan re-reports the file,
/// and the exactly-once assertion fails.
#[test]
fn a_cloud_placeholder_never_loops() {
    let placeholder: Arc<Mutex<HashSet<PathBuf>>> = Arc::default();
    let ph = placeholder.clone();
    let tuning = Tuning { rescan_every: Duration::from_millis(250), recheck: Duration::from_millis(150), ..fast() };
    let rig = Rig::tuned(Fake::default(), Tmp::new("state"), tuning, move |c| {
        c.dataless_override = Some(Arc::new(move |p: &Path| lock(&ph).contains(p)));
    });
    let dir = Tmp::new("noloop");
    let cloud = dir.write("Board pack.pdf", "%PDF in the cloud");
    dir.write("local.md", "here");
    lock(&placeholder).insert(cloud.clone());
    let id = rig.add(&dir.0);
    rig.wait("the local file", |s, _| s.ingests.len() == 1);
    for _ in 0..20 {
        lock(&rig.watcher.core).on_event(&cloud); // the provider touching its xattrs
        std::thread::sleep(Duration::from_millis(50));
    }
    std::thread::sleep(Duration::from_millis(1500)); // ~6 periodic rescans, ~10 rechecks
    let waits = lock(&rig.log).iter().filter(|a| a.kind == "waiting_download").count();
    assert_eq!(waits, 1, "the placeholder was reported more than once");
    {
        let s = lock(&rig.fake.0);
        assert_eq!(s.resolves.get("Board pack.pdf"), None, "a placeholder was hashed (= downloaded)");
        assert_eq!(s.tries.get("Board pack.pdf"), None);
    }
    let v = rig.view(&id);
    assert_eq!((v.status.waiting_download, v.status.failed, v.status.pending), (1, 0, 0), "{:?}", v.status);
    // Downloaded: added once.
    lock(&placeholder).clear();
    rig.wait("the downloaded file", |s, _| s.ingests.len() == 2);
}

/// The app killed half-way through a big first import resumes where it stopped: what it had
/// already added is not read again.
///
/// DELIBERATE-BREAK (applied, failed, restored): removing the once-a-second `flush_indexes` in the
/// worker's job loop — nothing is on disk until the whole queue drains, the snapshot taken
/// mid-import is empty, and the "resumes" assertion fails.
#[test]
fn a_crash_mid_import_resumes_without_rereading_what_was_done() {
    let fake = Fake::default();
    lock(&fake.0).delay = Duration::from_millis(350);
    let state = Tmp::new("state");
    let dir = Tmp::new("crash");
    for i in 0..10 {
        dir.write(&format!("doc{i}.md"), &format!("document {i}"));
    }
    let crashed = Tmp::new("crashed-state");
    {
        let rig = Rig::with(fake.clone(), Tmp::borrowed(&state.0), |_| {});
        rig.add(&dir.0);
        rig.wait("five ingests", |s, _| s.ingests.len() >= 5);
        // What was on disk at that instant is what a SIGKILL / power loss would leave.
        copy_dir(&state.0, &crashed.0);
    }
    let index_file = std::fs::read_dir(crashed.p("index")).ok().and_then(|mut r| r.next()).map(|e| e.unwrap().path());
    let saved: HashMap<String, IndexEntry> = index_file
        .and_then(|p| std::fs::read(p).ok())
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    let done: Vec<String> = saved.iter().filter(|(_, e)| e.doc_id.is_some())
        .map(|(k, _)| Path::new(k).file_name().unwrap().to_string_lossy().into_owned()).collect();
    assert!(done.len() >= 2, "nothing was persisted mid-import: {saved:?}");
    let fake2 = Fake::default();
    let rig = Rig::with(fake2.clone(), Tmp::borrowed(&crashed.0), |_| {});
    rig.wait("the rest", |s, _| s.ingests.len() >= 10 - done.len());
    rig.settle();
    let s = lock(&fake2.0);
    for name in &done {
        assert_eq!(s.tries.get(name), None, "{name} was added before the crash and read again after it");
    }
    let mut all: HashSet<String> = s.ingests.iter().map(|(p, _)| Path::new(p).file_name().unwrap().to_string_lossy().into_owned()).collect();
    all.extend(done.iter().cloned());
    assert_eq!(all.len(), 10, "a file was lost across the crash");
}

/// The safety net: with the FSEvents stream dead (as after a bad sleep), the periodic rescan still
/// sees an added, an edited and a deleted file — and never re-reads an unchanged one.
///
/// DELIBERATE-BREAK (applied, failed, restored): deleting the periodic-rescan block in `tick` —
/// nothing after the stream dies is ever seen and the wait times out.
#[test]
fn a_periodic_rescan_catches_what_a_dead_stream_missed() {
    let tuning = Tuning { rescan_every: Duration::from_millis(600), ..fast() };
    let rig = Rig::tuned(Fake::default(), Tmp::new("state"), tuning, |_| {});
    let dir = Tmp::new("safetynet");
    dir.write("keep.md", "unchanged all along");
    dir.write("edit.md", "v1");
    let gone = dir.write("gone.md", "to be deleted");
    let id = rig.add(&dir.0);
    rig.wait("three ingests", |s, _| s.ingests.len() == 3);
    rig.settle();
    rig.watcher.kill_stream_silently(&id);
    std::thread::sleep(Duration::from_millis(50));
    dir.write("new.md", "arrived while nobody listened");
    std::thread::sleep(Duration::from_millis(20));
    dir.write("edit.md", "v2, longer than v1");
    std::fs::remove_file(&gone).unwrap();
    rig.wait("the add, the edit and the delete", |s, _| {
        s.tries.get("new.md") == Some(&1) && s.tries.get("edit.md") == Some(&2)
            && s.sources.get("gone.md").map(|x| x.1 == "missing").unwrap_or(false)
    });
    std::thread::sleep(Duration::from_millis(1300)); // two more rescans
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.resolves.get("keep.md"), Some(&1), "an unchanged file was re-read by a rescan");
    assert_eq!(s.tries.get("keep.md"), Some(&1));
    drop(s);
    assert!(rig.view(&id).status.last_scan_ms.is_some());
}

/// A wake from sleep (the wall clock jumps past the monotonic one) re-arms every FSEvents stream
/// and rescans: a change made while asleep is picked up at once, and the NEW stream sees the next
/// change (the periodic safety net is an hour away here, so only a live stream can).
///
/// DELIBERATE-BREAK (applied, failed, restored): `self.rearm.insert(id.clone());` removed from
/// `on_wake` — the asleep change is found by the rescan but no stream is started again, and the
/// stream-count assertion fails.
#[test]
fn a_wake_from_sleep_rearms_dead_streams_and_rescans() {
    let skew = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let sk = skew.clone();
    let rig = Rig::with(Fake::default(), Tmp::new("state"), move |c| {
        c.wall_ms = Arc::new(move || now_ms() + sk.load(Ordering::SeqCst));
    });
    let dir = Tmp::new("wake");
    dir.write("a.md", "before sleep");
    let id = rig.add(&dir.0);
    rig.wait("a.md", |s, _| s.ingests.len() == 1);
    rig.settle();
    rig.watcher.kill_stream_silently(&id);
    assert_eq!(rig.watcher.stream_count(), 0);
    dir.write("asleep.md", "written while the stream was dead");
    std::thread::sleep(Duration::from_millis(400));
    assert_eq!(lock(&rig.fake.0).ingests.len(), 1, "nothing should see it yet");
    skew.store(3_600_000, Ordering::SeqCst); // an hour of sleep
    rig.wait("the asleep change", |s, _| s.tries.get("asleep.md") == Some(&1));
    rig.wait_view(&id, "a live stream again", |v| v.status.live);
    assert_eq!(rig.watcher.stream_count(), 1);
    std::thread::sleep(Duration::from_millis(200));
    dir.write("after.md", "after waking");
    rig.wait("the after-wake change, seen by the new stream", |s, _| s.tries.get("after.md") == Some(&1));
}

/// The status a person sees: failures counted WITH their reasons (and still there after a
/// restart), when the folder was last scanned, and whether its stream is live.
///
/// DELIBERATE-BREAK (applied, failed, restored): `remember_why(…)` → `remember(…)` in the
/// `extracted != true` branch of `ingest_one` — the failure's reason is lost ("not_readable"),
/// and the reasons assertion fails.
#[test]
fn the_status_counts_failures_with_reasons_and_the_last_scan() {
    let fake = Fake::default();
    lock(&fake.0).decline.insert("broken.md".into());
    lock(&fake.0).fail_500.insert("deck.md".into());
    let state = Tmp::new("state");
    let dir = Tmp::new("failures");
    dir.write("broken.md", "damaged");
    dir.write("deck.md", "makes the engine fail");
    dir.write("good.md", "fine");
    let id = {
        let rig = Rig::with(fake.clone(), Tmp::borrowed(&state.0), |_| {});
        let id = rig.add(&dir.0);
        rig.wait_view(&id, "two failures", |v| v.status.failed == 2);
        let v = rig.view(&id);
        assert_eq!(v.status.tracked, 1);
        assert!(v.status.live, "the folder's stream is armed");
        assert!(v.status.last_scan_ms.is_some());
        let mut reasons: Vec<(String, String)> = v.status.failures.iter()
            .map(|f| (Path::new(&f.path).file_name().unwrap().to_string_lossy().into_owned(), f.reason.clone())).collect();
        reasons.sort();
        assert_eq!(reasons, vec![("broken.md".into(), "damaged".into()), ("deck.md".into(), "engine_failed".into())]);
        rig.settle();
        id
    };
    let core = Core::new(state.0.clone(), fast(), Arc::new(Fake::default()), Arc::new(|_: &Activity| {}));
    let v = core.view(&id).unwrap();
    assert_eq!(v.status.failed, 2, "failures (and their reasons) survive a restart");
    assert!(v.status.failures.iter().any(|f| f.reason == "damaged" && f.detail.as_deref() == Some("the file is damaged")));
}

/// A watched folder that disappears (renamed away, an unmounted drive) says so — and, once it is
/// back, is rescanned and gets a NEW live stream, without re-reading what it already had.
///
/// DELIBERATE-BREAK (applied, failed, restored): dropping `self.rearm.insert(id.clone())` from
/// `check_access`'s recovery arm — the folder is rescanned but no new stream is started, and the
/// stream-count assertion fails.
#[test]
fn a_folder_that_disappears_and_comes_back_is_watched_again() {
    let rig = Rig::new();
    let parent = Tmp::new("comeback");
    let dir = parent.p("Project");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("a.md"), "alpha").unwrap();
    let id = rig.add(&dir);
    rig.wait("a.md", |s, _| s.ingests.len() == 1);
    rig.settle();
    std::fs::rename(&dir, parent.p("Project-away")).unwrap();
    rig.wait_view(&id, "missing_root", |v| v.status.state == "missing_root");
    // What a stream on a vanished path may amount to: dead, without anyone being told.
    rig.watcher.kill_stream_silently(&id);
    std::fs::rename(parent.p("Project-away"), &dir).unwrap();
    rig.wait_view(&id, "watching again", |v| v.status.state == "watching");
    let deadline = Instant::now() + Duration::from_secs(5);
    while rig.watcher.stream_count() == 0 && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(40));
    }
    assert_eq!(rig.watcher.stream_count(), 1, "the folder came back but no stream was started for it");
    std::thread::sleep(Duration::from_millis(100));
    std::fs::write(dir.join("b.md"), "beta").unwrap();
    rig.wait("b.md", |s, _| s.tries.get("b.md") == Some(&1));
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.tries.get("a.md"), Some(&1), "a.md was re-read after the folder came back");
    assert_eq!(s.sources["a.md"].1, "present", "the folder going away is not every file being deleted");
}


/// A TRANSIENT failure (the engine busy, the file locked: `retry_after_s` in the answer) is asked
/// again — it is not a verdict on the file, so it is never remembered as "not added".
///
/// DELIBERATE-BREAK (applied, failed, restored): removing the `retry_after_s` branch in
/// `ingest_one` — the first busy answer is remembered as declined, the file is never added, and
/// the wait times out.
#[test]
fn a_transient_engine_failure_is_asked_again_not_remembered_as_declined() {
    let fake = Fake::default();
    lock(&fake.0).transient.insert("busy.md".into(), 2);
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("transient");
    dir.write("busy.md", "added once the memory is free");
    let id = rig.add(&dir.0);
    rig.wait("the third try succeeds", |s, _| s.ingests.len() == 1);
    rig.settle();
    let s = lock(&rig.fake.0);
    assert_eq!(s.tries.get("busy.md"), Some(&3));
    assert_eq!(s.sources["busy.md"].1, "present", "the watched-from record must be written");
    drop(s);
    let v = rig.view(&id);
    assert_eq!((v.status.tracked, v.status.failed), (1, 0));
}

/// …and a file the engine stays busy on is given up on after a bounded number of asks, with the
/// engine's own reason — never a loop.
#[test]
fn a_file_that_stays_transiently_failing_is_given_up_on_with_its_reason() {
    let fake = Fake::default();
    lock(&fake.0).transient.insert("stuck.md".into(), 1000);
    let rig = Rig::with(fake, Tmp::new("state"), |_| {});
    let dir = Tmp::new("stuck");
    dir.write("stuck.md", "never free");
    let id = rig.add(&dir.0);
    rig.wait_view(&id, "the give-up", |v| v.status.failed == 1);
    rig.settle();
    assert_eq!(lock(&rig.fake.0).tries.get("stuck.md"), Some(&(MAX_ENGINE_FAILURES as usize)));
    assert_eq!(rig.view(&id).status.failures[0].reason, "engine_busy");
}

/// A file CanonGraph may not open is reported once (not at every rescan), shown as a failure, and
/// added as soon as it becomes readable — even though fixing permissions changes no mtime.
///
/// DELIBERATE-BREAK (applied, failed, restored): also remembering the refusal in the index
/// (`remember_why(…, Some("permission_denied"), …)` before the `denied` insert) — the rescan sees
/// an unchanged stat, the chmod is never noticed, and the wait for the ingest times out.
#[test]
fn an_unreadable_file_is_reported_once_and_added_once_readable() {
    use std::os::unix::fs::PermissionsExt;
    let tuning = Tuning { rescan_every: Duration::from_millis(300), ..fast() };
    let rig = Rig::tuned(Fake::default(), Tmp::new("state"), tuning, |_| {});
    let dir = Tmp::new("denied");
    let f = dir.write("locked.md", "not yours to read yet");
    let mtime = std::fs::metadata(&f).unwrap().modified().unwrap();
    std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o000)).unwrap();
    let id = rig.add(&dir.0);
    rig.wait_view(&id, "a permission failure", |v| v.status.failures.iter().any(|x| x.reason == "permission_denied"));
    std::thread::sleep(Duration::from_millis(1000)); // three rescans
    let said = lock(&rig.log).iter().filter(|a| a.reason.as_deref() == Some("permission_denied")).count();
    assert_eq!(said, 1, "reported at every rescan");
    std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o644)).unwrap();
    assert_eq!(std::fs::metadata(&f).unwrap().modified().unwrap(), mtime, "chmod must not move mtime");
    rig.wait("the now-readable file", |s, _| s.ingests.len() == 1);
    rig.settle();
    assert_eq!(rig.view(&id).status.failed, 0);
}


/// The same folder rename, but found by a RESCAN (the periodic safety net, or the one after a
/// wake) before FSEvents' debounce elapsed — measured in the real-engine run: the rescan saw the
/// old paths gone and archived them at once, then recognised the moves a second later. Driven
/// through `Core` + `pump` with no FSEvents at all, so only the rescan's own ordering is tested.
///
/// DELIBERATE-BREAK (applied, failed, restored): `rescan_with` pushing `Job::Gone` for vanished
/// files directly (the pre-cg33f code) — the three files are reported missing before they are
/// recognised as moved, and the no-missing assertion fails.
#[test]
fn a_rescan_that_finds_a_renamed_folder_moves_its_files_without_archiving_them() {
    let fake = Fake::default();
    let state = Tmp::new("state");
    let dir = Tmp::new("rescan-rename");
    dir.write("q3/one.md", "one");
    dir.write("q3/two.md", "two");
    dir.write("q3/inner/three.md", "three");
    let log: Arc<Mutex<Vec<Activity>>> = Arc::default();
    let l2 = log.clone();
    let core = Mutex::new(Core::new(state.0.clone(), fast(), Arc::new(fake.clone()),
                                    Arc::new(move |a: &Activity| lock(&l2).push(a.clone()))));
    let id = lock(&core).add(&dir.0, "work", WatchKind::Folder).unwrap().spec.id;
    let drive = |core: &Mutex<Core>| {
        for _ in 0..30 {
            pump(core);
            std::thread::sleep(Duration::from_millis(40));
        }
    };
    drive(&core);
    assert_eq!(lock(&fake.0).ingests.len(), 3);
    std::fs::rename(dir.p("q3"), dir.p("2024-q3")).unwrap();
    lock(&core).rescan_with(&id, true);
    drive(&core);
    let s = lock(&fake.0);
    assert_eq!(s.docs.len(), 3);
    for d in ["one.md", "two.md", "three.md"] {
        assert!(s.sources[d].0.contains("/2024-q3/") && s.sources[d].1 == "present", "{d}: {:?}", s.sources[d]);
    }
    drop(s);
    let log = lock(&log);
    assert!(kinds(&log, "missing").is_empty(), "archived on the way: {:?}", kinds(&log, "missing"));
    assert_eq!(kinds(&log, "moved").len(), 3);
}

// ── cg360: a watched folder that moved ──────────────────────────────────────────────────────

fn done(r: Reconnect) -> WatchView {
    match r {
        Reconnect::Done(v) => v,
        Reconnect::Confirm(c) => panic!("expected a reconnect, got a question: {c:?}"),
    }
}

/// The files of `names` under `root`, as the index would sample them (relative path and size).
fn sample_of(root: &Path, names: &[&str]) -> Vec<SampleFile> {
    names
        .iter()
        .map(|n| SampleFile { rel: n.to_string(), size: std::fs::metadata(root.join(n)).unwrap().len() })
        .collect()
}

/// Files `a.md`, `b.md`, `sub/c.md`, `sub/d.md` under `root`.
fn fill(root: &Path) -> Vec<SampleFile> {
    for (r, body) in [("a.md", "alpha"), ("b.md", "beta"), ("sub/c.md", "gamma"), ("sub/d.md", "delta")] {
        let p = root.join(r);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, body).unwrap();
    }
    sample_of(root, &["a.md", "b.md", "sub/c.md", "sub/d.md"])
}

#[test]
fn a_renamed_top_folder_with_the_same_shape_below_is_found_with_a_full_score() {
    let t = Tmp::new("moved1");
    let new = t.p("Drive-Larch/Alder Site - Docs/Rowan/Inputs");
    let sample = fill(&new);
    std::fs::create_dir_all(t.p("Drive-Birch/Other")).unwrap();
    let missing = t.p("Drive-Shared-Larch/Alder Site - Docs/Rowan/Inputs");
    let found = find_moved_root(&missing, &sample, FIND_BUDGET);
    assert_eq!(found, vec![Candidate { path: new.to_string_lossy().into_owned(), matched: 4, sampled: 4 }]);
}

#[test]
fn a_dropped_leading_component_is_found() {
    let t = Tmp::new("moved2");
    let new = t.p("Drive-Larch/Rowan/Inputs");
    let sample = fill(&new);
    let missing = t.p("Drive-Shared-Larch/Alder Site - Docs/Rowan/Inputs");
    let found = find_moved_root(&missing, &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1, "{found:?}");
    assert_eq!(found[0].path, new.to_string_lossy());
    // and one folder level deeper than the surviving ancestor's children
    let t2 = Tmp::new("moved2b");
    let new2 = t2.p("Drive-Larch/Alder Site - Docs/Rowan/Inputs");
    let sample2 = fill(&new2);
    let missing2 = t2.p("Drive-Shared-Larch/Rowan/Inputs");
    let found2 = find_moved_root(&missing2, &sample2, FIND_BUDGET);
    assert_eq!(found2.len(), 1, "a folder gained in between is found through the child folders: {found2:?}");
    assert_eq!(found2[0].path, new2.to_string_lossy());
}

#[test]
fn of_two_look_alikes_only_the_one_holding_the_indexed_files_is_returned() {
    let t = Tmp::new("moved3");
    let real = t.p("Drive-Larch/Rowan/Inputs");
    let sample = fill(&real);
    let twin = t.p("Drive-Sorrel/Rowan/Inputs");
    std::fs::create_dir_all(&twin).unwrap();
    std::fs::write(twin.join("a.md"), "other").unwrap(); // one file in common name only: below the bar
    let missing = t.p("Drive-Shared-Larch/Rowan/Inputs");
    let found = find_moved_root(&missing, &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1, "{found:?}");
    assert_eq!(found[0].path, real.to_string_lossy());
}

#[test]
fn nothing_to_go_on_means_no_candidates() {
    let t = Tmp::new("moved4");
    let new = t.p("Drive-Larch/Rowan/Inputs");
    let sample = fill(&new);
    // no sample: never
    assert!(find_moved_root(&t.p("Drive-Shared-Larch/Rowan/Inputs"), &[], FIND_BUDGET).is_empty());
    // the watched folder sat directly under the surviving ancestor: too little to go on
    std::fs::create_dir_all(t.p("Inputs/x")).unwrap();
    assert!(find_moved_root(&t.p("Gone"), &sample, FIND_BUDGET).is_empty());
    // a folder that still exists is not "moved"
    assert!(find_moved_root(&new, &sample, FIND_BUDGET).is_empty());
}

#[test]
fn the_search_stays_inside_its_budget() {
    let t = Tmp::new("moved5");
    // 120 look-alike-less siblings, then the real one last in name order
    for i in 0..120 {
        std::fs::create_dir_all(t.p(&format!("Drive-A{i:03}/Misc"))).unwrap();
    }
    let new = t.p("Drive-Zlarch/Rowan/Inputs");
    let sample = fill(&new);
    let missing = t.p("Drive-Shared-Larch/Rowan/Inputs");
    let (found, used) = find_moved_root_counted(&missing, &sample, 60);
    assert!(used <= 60, "used {used} probes with a budget of 60");
    assert!(found.is_empty(), "the real folder is past the budget and must not be reached: {found:?}");
    let (found, used) = find_moved_root_counted(&missing, &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1);
    assert!(used > 60 && used <= FIND_BUDGET);
    // a budget of nothing probes nothing
    assert_eq!(find_moved_root_counted(&missing, &sample, 0), (Vec::new(), 0));
}

/// A reconnect rig with no threads: a `Core` driven by `pump`, a log of activity.
struct Moved {
    fake: Fake,
    core: Mutex<Core>,
    log: Arc<Mutex<Vec<Activity>>>,
    state: PathBuf,
    _state_tmp: Tmp,
    base: Tmp,
    id: String,
    old: PathBuf,
}

fn drain(core: &Mutex<Core>) {
    for _ in 0..40 {
        pump(core);
        std::thread::sleep(Duration::from_millis(250));
        if lock(core).idle() {
            pump(core);
            return;
        }
    }
    panic!("never idle");
}

impl Moved {
    fn new(tag: &str) -> Moved {
        let fake = Fake::default();
        let state = Tmp::new("state");
        let base = Tmp::new(tag);
        let old = base.p("Drive-Shared-Larch/Rowan/Inputs");
        fill(&old);
        let log: Arc<Mutex<Vec<Activity>>> = Arc::default();
        let l2 = log.clone();
        let sink: Sink = Arc::new(move |a: &Activity| lock(&l2).push(a.clone()));
        let tuning = Tuning { stable_window: Duration::from_millis(150), ..fast() };
        let core = Mutex::new(Core::new(state.0.clone(), tuning, Arc::new(fake.clone()), sink));
        let id = lock(&core).add(&old, "work", WatchKind::Folder).unwrap().spec.id;
        drain(&core);
        assert_eq!(lock(&fake.0).docs.len(), 4);
        Moved { fake, core, log, state: state.0.clone(), _state_tmp: state, base, id, old }
    }

    /// The cloud drive renames its top folder, and the watch notices.
    fn rename_away(&self) -> PathBuf {
        let new_top = self.base.p("Drive-Larch");
        std::fs::rename(self.base.p("Drive-Shared-Larch"), &new_top).unwrap();
        lock(&self.core).rescan(&self.id);
        assert_eq!(lock(&self.core).view(&self.id).unwrap().status.state, "missing_root");
        new_top.join("Rowan/Inputs")
    }
}

#[test]
fn reconnect_keeps_the_watch_and_re_keys_the_index_as_missing() {
    let m = Moved::new("reconnect");
    let new = m.rename_away();
    // the page's flow: candidates, then reconnect to the one found
    let (root, sample) = lock(&m.core).candidates(&m.id);
    assert_eq!(root, m.old);
    assert_eq!(sample.len(), 4);
    let found = find_moved_root(&root, &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].path, new.to_string_lossy());
    let view = done(lock(&m.core).reconnect(&m.id, Path::new(&found[0].path), false).unwrap());
    assert_eq!(view.spec.id, m.id, "the same watch");
    assert_eq!(view.spec.path, new.to_string_lossy());
    assert_eq!(view.spec.memory, "work");
    assert_eq!(view.spec.previous_paths, vec![m.old.to_string_lossy().into_owned()]);
    assert_ne!(view.status.state, "missing_root");
    {
        let c = lock(&m.core);
        let idx = &c.watches[&m.id].index;
        assert_eq!(idx.len(), 4);
        for (k, e) in idx {
            assert!(Path::new(k).starts_with(&new), "{k} was not re-keyed");
            assert!(e.missing, "{k} must be marked missing so the next scan asks the engine");
            assert!(e.doc_id.is_some(), "the document link is kept");
        }
        assert!(c.rearm.contains(&m.id), "a new stream must be started for the new folder");
    }
    // activity: one `reconnected` row, "from <old>"
    let log = lock(&m.log);
    let rec: Vec<&Activity> = log.iter().filter(|a| a.kind == "reconnected").collect();
    assert_eq!(rec.len(), 1);
    assert_eq!(rec[0].detail.as_deref(), Some(format!("from {}", m.old.display()).as_str()));
    drop(log);
    // persisted and reloaded
    let reloaded = Core::new(m.state.clone(), fast(), Arc::new(Fake::default()), Arc::new(|_: &Activity| {}));
    let v = reloaded.view(&m.id).expect("the watch survives a restart");
    assert_eq!(v.spec.path, new.to_string_lossy());
    assert_eq!(v.spec.previous_paths, vec![m.old.to_string_lossy().into_owned()]);
    assert_eq!(reloaded.watches[&m.id].index.len(), 4);
    assert!(reloaded.watches[&m.id].index.keys().all(|k| Path::new(k).starts_with(&new)));
}

#[test]
fn only_the_last_three_previous_places_are_remembered() {
    let m = Moved::new("prev3");
    let mut top = "Drive-Shared-Larch".to_string();
    for n in 0..5 {
        let next_top = format!("Hop{n}");
        std::fs::rename(m.base.p(&top), m.base.p(&next_top)).unwrap();
        lock(&m.core).rescan(&m.id);
        let v = done(lock(&m.core).reconnect(&m.id, &m.base.p(&format!("{next_top}/Rowan/Inputs")), false).unwrap());
        assert!(v.spec.previous_paths.len() <= PREVIOUS_PATHS_KEPT);
        top = next_top;
    }
    let v = lock(&m.core).view(&m.id).unwrap();
    assert_eq!(v.spec.previous_paths.len(), 3);
    assert!(v.spec.previous_paths.last().unwrap().ends_with("Hop3/Rowan/Inputs"));
}

#[test]
fn reconnect_is_refused_when_it_should_be() {
    let m = Moved::new("refuse");
    let elsewhere = Tmp::new("elsewhere");
    let target = elsewhere.p("Rowan/Inputs");
    fill(&target);
    // the old folder is still there
    let err = lock(&m.core).reconnect(&m.id, &target, false).unwrap_err();
    assert!(err.contains("still where it was"), "{err}");
    assert_eq!(lock(&m.core).view(&m.id).unwrap().spec.path, m.old.to_string_lossy());
    // a second watch of the same project
    let other = Tmp::new("otherwatch");
    fill(&other.p("Sorrel"));
    lock(&m.core).add(&other.p("Sorrel"), "work", WatchKind::Folder).unwrap();
    // the folder goes away
    std::fs::rename(m.base.p("Drive-Shared-Larch"), m.base.p("Drive-Larch")).unwrap();
    lock(&m.core).rescan(&m.id);
    // overlap: the other watch itself, and a folder inside it
    for bad in [other.p("Sorrel"), other.p("Sorrel/sub")] {
        let err = lock(&m.core).reconnect(&m.id, &bad, false).unwrap_err();
        assert!(err.contains("overlaps a folder this project already watches"), "{err}");
    }
    // a file is not a folder
    let file = elsewhere.p("Rowan/Inputs/a.md");
    let err = lock(&m.core).reconnect(&m.id, &file, false).unwrap_err();
    assert!(err.contains("not a folder"), "{err}");
    // and a path that does not exist
    assert!(lock(&m.core).reconnect(&m.id, &elsewhere.p("nope"), false).is_err());
    // nothing changed by any of the refusals
    let v = lock(&m.core).view(&m.id).unwrap();
    assert_eq!(v.spec.path, m.old.to_string_lossy());
    assert!(v.spec.previous_paths.is_empty());
    assert_eq!(v.status.state, "missing_root");
    // the same folder in ANOTHER project is fine
    let mut c = lock(&m.core);
    let new = m.base.p("Drive-Larch/Rowan/Inputs");
    c.add(&new, "other-project", WatchKind::Folder).unwrap();
    assert!(c.reconnect(&m.id, &new, false).is_ok(), "overlap is judged inside one project only");
}

#[test]
fn after_a_reconnect_an_edited_file_is_resolved_and_the_rest_recorded_at_the_new_path_under_the_same_document() {
    let m = Moved::new("rescan");
    let new = m.rename_away();
    // b.md is edited while the folder is disconnected
    std::fs::write(new.join("b.md"), "beta, edited meanwhile").unwrap();
    let before: HashMap<String, usize> = lock(&m.fake.0).resolves.clone();
    let ingests_before = lock(&m.fake.0).ingests.len();
    lock(&m.core).reconnect(&m.id, &new, false).unwrap();
    drain(&m.core);
    let s = lock(&m.fake.0);
    // the edited file is resolved and ingested; the ones that did not change are only re-linked:
    // never hashed (no resolve) and never ingested again
    assert_eq!(s.resolves.get("b.md"), Some(&(before["b.md"] + 1)), "the edited file must be resolved");
    for name in ["a.md", "c.md", "d.md"] {
        assert_eq!(s.resolves.get(name), Some(&before[name]), "{name} was read although it did not change");
    }
    assert_eq!(s.ingests.len(), ingests_before + 1, "{:?}", &s.ingests[ingests_before..]);
    // one document per file, no duplicates
    assert_eq!(s.docs.len(), 4, "{:?}", s.docs.keys().collect::<Vec<_>>());
    for (doc, rel) in [("a.md", "a.md"), ("b.md", "b.md"), ("c.md", "sub/c.md"), ("d.md", "sub/d.md")] {
        let (p, st) = &s.sources[doc];
        assert_eq!(p, &new.join(rel).to_string_lossy().into_owned(), "{doc} is not recorded at its new path");
        assert_eq!(st, "present");
    }
    // the resolve query carried where each file used to be
    // the resolve query carried where the edited file used to be, and where the watch is now
    let call = s.resolve_log.iter().rev().find(|c| c.name == "b.md").unwrap();
    assert_eq!(call.was_roots, vec![m.old.to_string_lossy().into_owned()]);
    assert_eq!(call.root.as_deref(), Some(new.to_string_lossy().as_ref()));
    assert_eq!(call.watch_id.as_deref(), Some(m.id.as_str()));
    // the edit arrived as a new version of its own document
    assert_eq!(s.docs["b.md"], sha256_file(&new.join("b.md")).unwrap());
    drop(s);
    // the entries just written were not removed by the "moved" clean-up
    let c = lock(&m.core);
    let idx = &c.watches[&m.id].index;
    assert_eq!(idx.len(), 4);
    assert!(idx.values().all(|e| !e.missing && e.doc_id.is_some()), "{idx:?}");
    assert_eq!(c.view(&m.id).unwrap().status.state, "watching");
}

#[test]
fn a_watch_before_any_reconnect_sends_no_was() {
    let m = Moved::new("nowas");
    let s = lock(&m.fake.0);
    assert!(!s.resolve_log.is_empty());
    assert!(s.resolve_log.iter().all(|c| c.was_roots.is_empty() && c.root.is_none()), "{:?}", s.resolve_log);
}

// ── cg360b: evidence before a folder is offered, and what a reconnect does to each file ───────

/// `n` files `f00.md`… of ten bytes each under `dir/sub`, as the index would have sampled them.
fn many(dir: &Path, n: usize, present: usize) -> Vec<SampleFile> {
    let mut out = Vec::new();
    std::fs::create_dir_all(dir.join("sub")).unwrap();
    for i in 0..n {
        let rel = format!("sub/f{i:02}.md");
        if i < present {
            std::fs::write(dir.join(&rel), "0123456789").unwrap();
        }
        out.push(SampleFile { rel, size: 10 });
    }
    out
}

#[test]
fn a_look_alike_folder_with_the_same_names_but_other_sizes_is_not_offered() {
    let t = Tmp::new("lookalike");
    let sample = sample_of(&{
        let orig = t.p("Elsewhere");
        fill(&orig);
        orig
    }, &["a.md", "b.md", "sub/c.md", "sub/d.md"]);
    let twin = t.p("Drive-Larch/Rowan/Inputs");
    for (r, body) in [("a.md", "x"), ("b.md", "y"), ("sub/c.md", "z"), ("sub/d.md", "w")] {
        std::fs::create_dir_all(twin.join(r).parent().unwrap()).unwrap();
        std::fs::write(twin.join(r), body).unwrap();
    }
    let found = find_moved_root(&t.p("Drive-Shared-Larch/Rowan/Inputs"), &sample, FIND_BUDGET);
    assert!(found.is_empty(), "{found:?}");
}

#[test]
fn two_of_fifty_is_not_offered_and_thirty_of_fifty_is_with_its_count() {
    let t = Tmp::new("bar");
    let missing = t.p("Drive-Shared-Larch/Rowan/Inputs");
    let thin = t.p("Drive-Larch/Rowan/Inputs");
    let sample = many(&thin, 50, 2);
    assert!(find_moved_root(&missing, &sample, FIND_BUDGET).is_empty());
    let t2 = Tmp::new("bar2");
    let thick = t2.p("Drive-Larch/Rowan/Inputs");
    let sample = many(&thick, 50, 30);
    let found = find_moved_root(&t2.p("Drive-Shared-Larch/Rowan/Inputs"), &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1, "{found:?}");
    assert_eq!((found[0].matched, found[0].sampled), (30, 50));
    // the bar itself
    assert!(meets_bar(30, 50) && !meets_bar(29, 50));
    assert!(meets_bar(3, 3) && !meets_bar(2, 3) && meets_bar(1, 1) && !meets_bar(0, 0));
    assert!(meets_bar(3, 4) && !meets_bar(2, 4));
}

#[test]
fn a_place_another_watch_of_the_project_already_covers_is_not_offered() {
    let m = Moved::new("overlap");
    let new = m.rename_away();
    let (root, sample) = lock(&m.core).candidates(&m.id);
    let found = find_moved_root(&root, &sample, FIND_BUDGET);
    assert_eq!(found.len(), 1);
    assert_eq!(lock(&m.core).offerable(&m.id, found.clone(), &m.base.0).len(), 1);
    // the person already added the moved folder as a watch of their own
    lock(&m.core).add(&new, "work", WatchKind::Folder).unwrap();
    assert!(lock(&m.core).offerable(&m.id, found.clone(), &m.base.0).is_empty());
    // outside the home folder: a reconnect would be refused, so it is not offered
    assert!(lock(&Mutex::new(Core::new(Tmp::new("s").0.clone(), fast(), Arc::new(Fake::default()), Arc::new(|_: &Activity| {}))))
        .offerable("none", found, Path::new("/nonexistent-home-for-test")).is_empty());
}

#[test]
fn a_folder_picked_by_hand_below_the_bar_asks_first_and_changes_nothing_until_forced() {
    let m = Moved::new("pick");
    m.rename_away();
    // a folder with only one of the four files, at the right size
    let other = Tmp::new("pickother");
    other.write("a.md", "alpha");
    other.write("zzz.md", "unrelated");
    let r = lock(&m.core).reconnect(&m.id, &other.0, false).unwrap();
    match r {
        Reconnect::Confirm(c) => {
            assert!(c.needs_confirm);
            assert_eq!((c.matched, c.sampled), (1, 4));
            assert_eq!(c.path, other.0.to_string_lossy());
        }
        Reconnect::Done(_) => panic!("must ask first"),
    }
    {
        let c = lock(&m.core);
        let v = c.view(&m.id).unwrap();
        assert_eq!(v.spec.path, m.old.to_string_lossy(), "nothing changed");
        assert!(v.spec.previous_paths.is_empty());
        assert_eq!(v.status.state, "missing_root");
        assert!(c.watches[&m.id].index.keys().all(|k| Path::new(k).starts_with(&m.old)));
    }
    let v = done(lock(&m.core).reconnect(&m.id, &other.0, true).unwrap());
    assert_eq!(v.spec.path, other.0.to_string_lossy());
    assert_eq!(v.spec.previous_paths, vec![m.old.to_string_lossy().into_owned()]);
}

#[test]
fn a_file_that_did_not_change_is_re_linked_at_its_new_place_without_being_read() {
    let m = Moved::new("relink");
    let new = m.rename_away();
    let (resolves, ingests) = {
        let s = lock(&m.fake.0);
        (s.resolves.clone(), s.ingests.len())
    };
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    let s = lock(&m.fake.0);
    assert_eq!(s.ingests.len(), ingests, "an unchanged file must not be ingested again");
    assert_eq!(s.resolves, resolves, "an unchanged file must not be hashed and resolved");
    for (doc, rel) in [("a.md", "a.md"), ("b.md", "b.md"), ("c.md", "sub/c.md"), ("d.md", "sub/d.md")] {
        assert_eq!(s.sources[doc], (new.join(rel).to_string_lossy().into_owned(), "present".to_string()));
    }
    drop(s);
    let c = lock(&m.core);
    assert!(c.watches[&m.id].index.values().all(|e| !e.missing && e.doc_id.is_some()));
}

#[test]
fn a_cloud_only_placeholder_is_re_linked_too_with_no_waiting_row() {
    let m = Moved::new("relinkph");
    let new = m.rename_away();
    let ph: Arc<Mutex<HashSet<PathBuf>>> = Arc::default();
    lock(&ph).insert(new.join("a.md"));
    lock(&ph).insert(new.join("sub/c.md"));
    let ph2 = ph.clone();
    lock(&m.core).dataless_override = Some(Arc::new(move |p: &Path| lock(&ph2).contains(p)));
    let ingests = lock(&m.fake.0).ingests.len();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    assert!(kinds(&lock(&m.log), "waiting_download").is_empty(), "no waiting row for an unchanged placeholder");
    let s = lock(&m.fake.0);
    assert_eq!(s.ingests.len(), ingests);
    assert_eq!(s.sources["a.md"].0, new.join("a.md").to_string_lossy());
    assert_eq!(s.sources["c.md"].0, new.join("sub/c.md").to_string_lossy());
    drop(s);
    let c = lock(&m.core);
    assert!(c.watches[&m.id].index.values().all(|e| !e.missing));
    assert!(c.waiting.is_empty());
}

#[test]
fn a_document_the_engine_forgot_meanwhile_is_treated_as_a_new_file() {
    let m = Moved::new("forgot");
    let new = m.rename_away();
    {
        let mut s = lock(&m.fake.0);
        s.docs.remove("a.md");
        s.sources.remove("a.md");
    }
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    let s = lock(&m.fake.0);
    assert_eq!(s.sources["a.md"].0, new.join("a.md").to_string_lossy(), "ingested again as a new document");
}

#[test]
fn a_file_deleted_while_disconnected_is_archived_by_the_ordinary_flow() {
    let m = Moved::new("deleted");
    let new = m.rename_away();
    std::fs::remove_file(new.join("sub/d.md")).unwrap();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    let s = lock(&m.fake.0);
    assert_eq!(s.sources["d.md"].1, "missing", "the engine must be told");
    assert_eq!(s.sources["c.md"].1, "present");
    assert!(s.docs.contains_key("d.md"), "the document itself is kept");
}

#[test]
fn a_file_renamed_while_disconnected_leaves_no_stale_entry_behind() {
    let m = Moved::new("renamed");
    let new = m.rename_away();
    std::fs::rename(new.join("a.md"), new.join("z.md")).unwrap();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    let c = lock(&m.core);
    let idx = &c.watches[&m.id].index;
    assert!(!idx.contains_key(new.join("a.md").to_string_lossy().as_ref()), "stale entry: {:?}", idx.keys());
    assert_eq!(idx[new.join("z.md").to_string_lossy().as_ref()].doc_id.as_deref(), Some("a.md"));
    assert_eq!(idx.len(), 4);
    assert!(idx.values().all(|e| !e.missing));
    assert!(kinds(&lock(&m.log), "missing").is_empty());
    assert_eq!(lock(&m.fake.0).sources["a.md"].0, new.join("z.md").to_string_lossy());
}

#[test]
fn reconnecting_twice_sends_both_previous_folders_newest_first() {
    let m = Moved::new("twice");
    let new1 = m.rename_away();
    done(lock(&m.core).reconnect(&m.id, &new1, false).unwrap());
    // moves again before the engine heard about any file
    std::fs::write(new1.join("b.md"), "beta, edited meanwhile").unwrap();
    std::fs::rename(m.base.p("Drive-Larch"), m.base.p("Drive-Birch")).unwrap();
    lock(&m.core).rescan(&m.id);
    let new2 = m.base.p("Drive-Birch/Rowan/Inputs");
    done(lock(&m.core).reconnect(&m.id, &new2, false).unwrap());
    drain(&m.core);
    let s = lock(&m.fake.0);
    let call = s.resolve_log.iter().rev().find(|c| c.name == "b.md").unwrap();
    assert_eq!(call.was_roots, vec![new1.to_string_lossy().into_owned(), m.old.to_string_lossy().into_owned()]);
    assert_eq!(s.sources["b.md"].0, new2.join("b.md").to_string_lossy());
    assert_eq!(s.docs.len(), 4);
}

#[test]
fn a_failed_save_leaves_the_watch_as_it_was() {
    let m = Moved::new("savefail");
    let new = m.rename_away();
    // make the config un-writable: its file name is taken by a folder
    let cfg = m.state.join("watches.json");
    let _ = std::fs::remove_file(&cfg);
    std::fs::create_dir_all(&cfg).unwrap();
    let err = lock(&m.core).reconnect(&m.id, &new, false).unwrap_err();
    assert!(!err.is_empty());
    let c = lock(&m.core);
    let v = c.view(&m.id).unwrap();
    assert_eq!(v.spec.path, m.old.to_string_lossy());
    assert!(v.spec.previous_paths.is_empty());
    assert_eq!(v.status.state, "missing_root");
    assert!(c.watches[&m.id].index.keys().all(|k| Path::new(k).starts_with(&m.old)));
}

#[test]
fn an_inbox_watch_cannot_be_reconnected() {
    let m = Moved::new("inbox");
    let inbox = m.base.p("Inbox");
    std::fs::create_dir_all(&inbox).unwrap();
    let id = lock(&m.core).add(&inbox, "work2", WatchKind::Inbox).unwrap().spec.id;
    std::fs::remove_dir_all(&inbox).unwrap();
    lock(&m.core).rescan(&id);
    let target = m.base.p("Elsewhere");
    std::fs::create_dir_all(&target).unwrap();
    let err = lock(&m.core).reconnect(&id, &target, true).unwrap_err();
    assert!(err.contains("Inbox"), "{err}");
    assert_eq!(lock(&m.core).view(&id).unwrap().spec.path, inbox.to_string_lossy());
}

/// Like `drain`, but every batch of due jobs runs in path order (or reversed), so a test can put
/// an original before or after its byte-copy.
fn drain_ordered(core: &Mutex<Core>, reverse: bool) {
    for _ in 0..40 {
        lock(core).tick();
        {
            let mut c = lock(core);
            let key = |j: &Job| match j {
                Job::File { path, .. } | Job::Gone { path, .. } => path.clone(),
            };
            let v = c.jobs.make_contiguous();
            v.sort_by(|a, b| if reverse { key(b).cmp(&key(a)) } else { key(a).cmp(&key(b)) });
        }
        loop {
            let job = lock(core).next_job();
            match job {
                Some(j) => run_job(core, j),
                None => break,
            }
        }
        lock(core).flush_indexes();
        if lock(core).idle() {
            return;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    panic!("never idle");
}

fn byte_copies_survive_a_reconnect(reverse: bool) {
    let m = Moved::new(if reverse { "copies-rev" } else { "copies-fwd" });
    // two byte-copies of a.md ("alpha"), each indexed with the ORIGINAL's document id
    std::fs::write(m.old.join("dup1.md"), "alpha").unwrap();
    std::fs::write(m.old.join("sub/dup2.md"), "alpha").unwrap();
    lock(&m.core).rescan(&m.id);
    drain(&m.core);
    {
        let c = lock(&m.core);
        for rel in ["dup1.md", "sub/dup2.md"] {
            let e = &c.watches[&m.id].index[m.old.join(rel).to_string_lossy().as_ref()];
            assert_eq!(e.doc_id.as_deref(), Some("a.md"), "{rel} is a duplicate of a.md");
        }
    }
    assert_eq!(lock(&m.fake.0).docs.len(), 4);
    let new = m.rename_away();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain_ordered(&m.core, reverse);
    {
        let s = lock(&m.fake.0);
        assert_eq!(s.sources["a.md"], (new.join("a.md").to_string_lossy().into_owned(), "present".to_string()),
                   "the original's row must end at the original's new path");
        assert!(s.refused_records >= 2, "both copies must have been refused: {}", s.refused_records);
        assert_eq!(s.docs.len(), 4, "a copy never becomes a document of its own: {:?}", s.docs.keys().collect::<Vec<_>>());
    }
    {
        let c = lock(&m.core);
        let idx = &c.watches[&m.id].index;
        assert_eq!(idx.len(), 6);
        assert!(idx.values().all(|e| !e.missing && e.doc_id.is_some()), "{idx:?}");
    }
    // edit one copy: it is its own document, never a version of the original's
    let alpha = lock(&m.fake.0).docs["a.md"].clone();
    std::fs::write(new.join("dup1.md"), "alpha, but edited").unwrap();
    lock(&m.core).rescan(&m.id);
    drain(&m.core);
    {
        let s = lock(&m.fake.0);
        assert_eq!(s.docs["a.md"], alpha, "the original's document was not touched by the copy's edit");
        assert!(s.docs.contains_key("dup1.md"), "{:?}", s.docs.keys().collect::<Vec<_>>());
        assert_eq!(s.sources["a.md"].0, new.join("a.md").to_string_lossy());
    }
    // delete the other copy: the original is not marked missing
    std::fs::remove_file(new.join("sub/dup2.md")).unwrap();
    lock(&m.core).rescan(&m.id);
    drain(&m.core);
    let s = lock(&m.fake.0);
    assert_eq!(s.sources["a.md"], (new.join("a.md").to_string_lossy().into_owned(), "present".to_string()));
}

#[test]
fn after_a_reconnect_a_byte_copy_never_takes_over_the_originals_source_original_first() {
    byte_copies_survive_a_reconnect(false);
}

#[test]
fn after_a_reconnect_a_byte_copy_never_takes_over_the_originals_source_copies_first() {
    byte_copies_survive_a_reconnect(true);
}

#[test]
fn only_a_missing_document_drops_the_entry_other_404s_keep_it_and_retry() {
    let m = Moved::new("relink404");
    let new = m.rename_away();
    lock(&m.fake.0).record_404 = Some("unknown_memory".into());
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    for _ in 0..4 {
        pump(&m.core);
        std::thread::sleep(Duration::from_millis(250));
    }
    {
        let c = lock(&m.core);
        let idx = &c.watches[&m.id].index;
        assert_eq!(idx.len(), 4, "no entry may be dropped for a gone memory");
        assert!(idx.values().all(|e| e.doc_id.is_some() && !e.sha256.is_empty()), "{idx:?}");
    }
    assert_eq!(lock(&m.fake.0).ingests.len(), 4, "nothing was read or ingested again");
}

#[test]
fn a_busy_project_during_re_link_is_retried_and_no_file_is_read_again() {
    let m = Moved::new("relinkbusy");
    let new = m.rename_away();
    lock(&m.fake.0).record_busy = 2;
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    for _ in 0..80 {
        pump(&m.core);
        let all_here = lock(&m.fake.0).sources.values().all(|(p, st)| p.starts_with(new.to_string_lossy().as_ref()) && st == "present");
        if all_here && lock(&m.fake.0).record_busy == 0 {
            break;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    let s = lock(&m.fake.0);
    assert_eq!(s.record_busy, 0);
    assert!(s.sources.values().all(|(p, st)| p.starts_with(new.to_string_lossy().as_ref()) && st == "present"), "{:?}", s.sources);
    assert_eq!(s.ingests.len(), 4, "busy is not 'source elsewhere': nothing may be read or ingested again");
    assert_eq!(s.refused_records, 0);
    drop(s);
    let c = lock(&m.core);
    assert!(c.watches[&m.id].index.values().all(|e| !e.sha256.is_empty() && !e.missing), "{:?}", c.watches[&m.id].index);
}

#[test]
fn a_busy_project_when_a_file_is_deleted_is_retried_until_the_engine_is_told() {
    let m = Moved::new("archivebusy");
    let new = m.rename_away();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    std::fs::remove_file(new.join("sub/d.md")).unwrap();
    lock(&m.fake.0).record_busy = 2;
    lock(&m.core).rescan(&m.id);
    for _ in 0..80 {
        pump(&m.core);
        if lock(&m.fake.0).sources["d.md"].1 == "missing" {
            break;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    assert_eq!(lock(&m.fake.0).sources["d.md"].1, "missing", "a busy answer must be retried, not swallowed");
}

#[test]
fn reconnecting_back_to_an_earlier_folder_leaves_no_previous_path_and_no_double_entry() {
    let m = Moved::new("back");
    let new = m.rename_away();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    // the folder moves back before anything was recorded; a stale entry still sits at an old key
    std::fs::rename(m.base.p("Drive-Larch"), m.base.p("Drive-Shared-Larch")).unwrap();
    lock(&m.core).rescan(&m.id);
    {
        let mut c = lock(&m.core);
        let stale = m.old.join("a.md").to_string_lossy().into_owned();
        let rt = c.watches.get_mut(&m.id).unwrap();
        let mut e = rt.index[new.join("a.md").to_string_lossy().as_ref()].clone();
        e.doc_id = Some("stale.md".into());
        rt.index.insert(stale, e);
    }
    let v = done(lock(&m.core).reconnect(&m.id, &m.old, false).unwrap());
    assert_eq!(v.spec.path, m.old.to_string_lossy());
    assert!(!v.spec.previous_paths.contains(&m.old.to_string_lossy().into_owned()), "{:?}", v.spec.previous_paths);
    assert_eq!(v.spec.previous_paths, vec![m.old.to_string_lossy().into_owned().replace("Drive-Shared-Larch", "Drive-Larch")]);
    let c = lock(&m.core);
    let idx = &c.watches[&m.id].index;
    assert_eq!(idx.len(), 4);
    assert_eq!(idx[m.old.join("a.md").to_string_lossy().as_ref()].doc_id.as_deref(), Some("a.md"),
               "the re-keyed entry replaces the stale one");
}

#[test]
fn deleting_a_byte_copy_says_nothing_about_the_original_and_forgets_the_copy() {
    let m = Moved::new("copydelete");
    std::fs::write(m.old.join("dup1.md"), "alpha").unwrap();
    lock(&m.core).rescan(&m.id);
    drain(&m.core);
    let new = m.rename_away();
    done(lock(&m.core).reconnect(&m.id, &new, false).unwrap());
    drain(&m.core);
    std::fs::remove_file(new.join("dup1.md")).unwrap();
    lock(&m.core).rescan(&m.id);
    drain(&m.core);
    assert!(lock(&m.fake.0).refused_records >= 1, "the copy's archive must have been refused");
    let c = lock(&m.core);
    let said: Vec<_> = c.activity.iter().filter(|a| a.kind == "missing").map(|a| (a.path.clone(), a.doc_id.clone())).collect();
    assert!(said.is_empty(), "the original is still here, nothing is missing: {said:?}");
    let rt = &c.watches[&m.id];
    assert!(!rt.index.contains_key(new.join("dup1.md").to_string_lossy().as_ref()), "the deleted copy is forgotten");
    assert!(rt.index.values().all(|e| !e.missing), "{:?}", rt.index);
    assert_eq!(c.view(&m.id).unwrap().status.missing, 0);
}

// ── s9b: state files and the worker thread ──────────────────────────────────────────────────

fn s9b_core(state: &Tmp) -> Core {
    Core::new(state.0.clone(), fast(), Arc::new(Fake::default()), Arc::new(|_: &Activity| {}))
}

#[test]
fn s9b_an_unreadable_watch_list_is_set_aside_not_treated_as_empty() {
    // A zero-length file (power loss on an unflushed rename) and a damaged one are not "no watches".
    for (tag, body) in [("zero", ""), ("junk", "{ not json")] {
        let state = Tmp::new(&format!("s9b-bad-{tag}"));
        state.write("watches.json", body);
        let (cfg, bad) = load_config(&state.0);
        assert!(bad && cfg.watches.is_empty(), "{tag}");
        assert!(!state.p("watches.json").exists(), "{tag}: moved, so the next save cannot overwrite it");
        assert_eq!(std::fs::read_to_string(state.p("watches.json.bad")).unwrap(), body, "{tag}");
        // the oldest evidence is never overwritten: the second goes to .bad.1, a third stays in place
        state.write("watches.json", "again");
        let (_, bad) = load_config(&state.0);
        assert!(bad);
        assert_eq!(std::fs::read_to_string(state.p("watches.json.bad")).unwrap(), body, "{tag}: first kept");
        assert_eq!(std::fs::read_to_string(state.p("watches.json.bad.1")).unwrap(), "again");
        state.write("watches.json", "third");
        let _ = load_config(&state.0);
        assert_eq!(std::fs::read_to_string(state.p("watches.json")).unwrap(), "third", "both names taken: left in place");
        assert_eq!(std::fs::read_to_string(state.p("watches.json.bad.1")).unwrap(), "again");
    }
}

#[test]
fn s9b_a_missing_or_good_watch_list_is_not_a_problem() {
    let state = Tmp::new("s9b-good");
    let (cfg, bad) = load_config(&state.0);
    assert!(!bad && cfg.watches.is_empty(), "first run: nothing to say");
    assert!(!state.p("watches.json.bad").exists());
    state.write("watches.json", r#"{"version":1,"watches":[]}"#);
    let (_, bad) = load_config(&state.0);
    assert!(!bad);
    assert!(state.p("watches.json").exists(), "a good file stays where it is");
}

#[test]
fn s9b_the_page_gets_one_plain_line_when_the_watch_list_was_unreadable() {
    let state = Tmp::new("s9b-line");
    state.write("watches.json", "\0\0\0");
    let core = s9b_core(&state);
    let rows = core.activity(10);
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].kind, "error");
    assert_eq!(rows[0].reason.as_deref(), Some("watch_list_unreadable"));
    assert!(rows[0].path.is_empty(), "no path in the line");
    assert!(core.specs().is_empty());
    // a clean start says nothing
    let clean = Tmp::new("s9b-line-clean");
    assert!(s9b_core(&clean).activity(10).is_empty());
}

#[test]
fn s9b_a_dead_worker_marks_every_watch_error_not_watching() {
    let state = Tmp::new("s9b-dead");
    let a = Tmp::new("s9b-dead-a");
    let b = Tmp::new("s9b-dead-b");
    let mut core = s9b_core(&state);
    core.add(&a.0, "work", WatchKind::Folder).unwrap();
    core.add(&b.0, "work", WatchKind::Folder).unwrap();
    for rt in core.watches.values_mut() {
        rt.status.state = "watching".into();
    }
    core.mark_all_error(WATCHER_STOPPED_NOTE);
    let views = core.views();
    assert_eq!(views.len(), 2);
    for v in views {
        assert_eq!(v.status.state, "error");
        assert_eq!(v.status.detail.as_deref(), Some(WATCHER_STOPPED_NOTE));
    }
}

#[test]
fn s9b_the_worker_ticks_after_each_job_and_survives_a_panic_visibly() {
    // The loop itself needs FSEvents; pin its shape from the source instead.
    let src = include_str!("watch.rs");
    let worker = &src[src.find("let crash_core").unwrap()..];
    let worker = &worker[..worker.find("expect(\"could not start the folder watcher thread\")").unwrap()];
    let after_job = &worker[worker.find("run_job(&worker_core, job)").unwrap()..];
    assert!(after_job.contains("c.tick()"), "a tick after each job");
    assert!(worker.contains("catch_unwind") && worker.contains("mark_all_error"));
}

#[test]
fn s9b_a_state_file_is_written_through_a_synced_temp_file() {
    let state = Tmp::new("s9b-atomic");
    let p = state.p("watches.json");
    atomic_write_synced(&p, b"one").unwrap();
    atomic_write_synced(&p, b"two").unwrap();
    assert_eq!(std::fs::read(&p).unwrap(), b"two");
    atomic_write(&p, b"three").unwrap();
    assert_eq!(std::fs::read(&p).unwrap(), b"three");
    assert!(!state.p("watches.tmp").exists());
    // source shape: the index flush stays unsynced, only the list the person made is synced
    let src = include_str!("watch.rs");
    let plain = &src[src.find("pub fn atomic_write(").unwrap()..];
    assert!(!plain[..plain.find("\n}\n").unwrap()].contains("sync_all"));
    let save = &src[src.find("pub fn save_config").unwrap()..];
    assert!(save[..save.find("\n    }\n").unwrap()].contains("atomic_write_synced"));
    let flush = &src[src.find("pub fn flush_indexes").unwrap()..];
    assert!(!flush[..flush.find("\n    }\n").unwrap()].contains("atomic_write_synced"));
}

#[test]
fn s9b_after_a_worker_panic_no_watch_can_say_watching_and_none_can_be_added() {
    let state = Tmp::new("s9b-dead2");
    let a = Tmp::new("s9b-dead2-a");
    let b = Tmp::new("s9b-dead2-b");
    let mut core = s9b_core(&state);
    let v = core.add(&a.0, "work", WatchKind::Folder).unwrap();
    core.mark_all_error(WATCHER_STOPPED_NOTE);
    // a rescan on a caller's thread would set "watching"; the view still says error
    core.watches.get_mut(&v.spec.id).unwrap().status.state = "watching".into();
    let now = core.view(&v.spec.id).unwrap();
    assert_eq!(now.status.state, "error");
    assert_eq!(now.status.detail.as_deref(), Some(WATCHER_STOPPED_NOTE));
    let err = core.add(&b.0, "work", WatchKind::Folder).unwrap_err();
    assert_eq!(err, WATCHER_STOPPED_NOTE);
    assert_eq!(core.specs().len(), 1, "nothing was saved for the refused folder");
    assert!(core.reconnect(&v.spec.id, &b.0, false).is_err());
}
