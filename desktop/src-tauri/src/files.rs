// Getting files in: folder expansion (`cg_expand_paths`) and the native picker (`cg_pick_files`).
// Both hand the webview path STRINGS; no filesystem permission is granted to the page.

use super::*;

// ---- getting files IN: the picker, and folder expansion (gate 4, I12) -------------------------
//
// Until this existed, drag-and-drop was the ONLY way to add a document, and a dropped FOLDER
// failed every time — `_rest_ingest_file` answers `reason="is_directory"` and there was nothing
// on either side that could turn a directory into the files inside it. Both halves are fixed
// here, in RUST, and that placement is the load-bearing decision:
//
//   * The webview must never read file BYTES. It names paths; the engine opens them. Expanding a
//     folder in JS would need a filesystem-read permission handed to the page, which is the exact
//     capability this app is built to withhold (see capabilities/main.toml). Walking here means
//     the page still only ever learns path STRINGS.
//   * The native file chooser is driven from `app.dialog()`, the plugin's RUST API, which is not
//     ACL-checked. So the picker ships with NO new capability at all — `plugin:dialog|open` stays
//     denied to the webview, exactly as `plugin:shell|execute` does, and `acl::` in main.rs pins that.

/// How deep below a chosen/dropped folder the walk descends. 6 clears an ordinary research tree
/// (`Project/2026/Q3/diligence/vendor/notes.md` is depth 5) without giving a mis-drop of `~` a
/// licence to enumerate a whole machine.
pub(crate) const WALK_MAX_DEPTH: usize = 6;

/// How many files one expansion may hand back. A data room is thousands of files and the person
/// must be able to import it in ONE drop (cg147: the old 500 cut a real folder silently at "319 of
/// 500"). The engine's import queue is durable and drains in the background, so a long list is
/// only a long wait, never a stall; what bounds the number is the memory of a path list (10,000
/// paths is ~1 MB) and the engine's request size, which the page chunks (`importer.svelte.ts`).
/// A walk that finds more than this STILL counts them (`files_over_cap`) and the page offers
/// "Import the rest" (`skip`).
pub(crate) const WALK_MAX_FILES: usize = 10_000;

/// How many directory entries the walk may LOOK AT, whether or not they are kept. The file cap
/// alone does not bound the walk: a tree with 400k skipped entries and 3 documents would satisfy
/// it while taking minutes of stat() calls. This is the bound that keeps the walk's COST finite.
/// 200,000 entries is one `read_dir` + one `symlink_metadata` each (about 10-50 microseconds on
/// the local disk: a few seconds), run on a blocking thread, never the UI's. The walk now keeps
/// COUNTING past `WALK_MAX_FILES` (it only stops adding), so this is also the bound on the count.
pub(crate) const WALK_MAX_ENTRIES: usize = 200_000;

/// What a walk found, and everything it decided not to hand back.
///
/// Every "skipped" counter exists because a silent omission is the failure mode of a file picker:
/// a user who drops 40 files and gets 37 must be able to see that, and why. The UI renders these.
#[derive(Debug, Default, Clone, PartialEq, serde::Serialize)]
pub(crate) struct Expansion {
    /// Absolute paths of regular files, in walk order. Never a directory.
    pub(crate) files: Vec<String>,
    /// Files in `files` whose data is not on this Mac yet (an iCloud / OneDrive / SharePoint
    /// placeholder). Found by the SAME check a watched folder uses (`watch::is_dataless`, one stat,
    /// never a read), so the page can say so before the engine opens each one and the provider
    /// downloads it. Never changes what is imported. Always empty off macOS.
    pub(crate) cloud_only_files: Vec<String>,
    /// Directories actually read (the top-level ones plus everything descended into).
    pub(crate) folders_walked: usize,
    /// Entries whose name begins with "." — `.git`, `.venv`, `.DS_Store`, `.ssh`.
    pub(crate) hidden_skipped: usize,
    /// Symlinks encountered inside a walked directory. Never followed: a symlink can point out of
    /// the tree the user chose (and back into it, which is an infinite walk).
    pub(crate) symlinks_skipped: usize,
    /// Entries that could not be read at all, or whose path is not valid UTF-8.
    pub(crate) unreadable: usize,
    /// 2.3: folders that are never documents (`node_modules`, `build`, `target`, … — the watcher's
    /// `IGNORED_DIRS`) and partial/temporary/lock files (`watch::transient_name`) — the SAME rules a
    /// watched folder applies, so "import this folder" and "keep it in sync" agree on what counts.
    pub(crate) ignored_skipped: usize,
    pub(crate) hit_file_cap: bool,
    /// cg147: files the walk FOUND but did not return because `max_files` was reached. With
    /// `files.len()` this is the honest total ("found 12,340, importing 10,000, 2,340 left out").
    pub(crate) files_over_cap: usize,
    /// cg147: files the walk passed over because the caller asked to `skip` that many (the first
    /// ones, already imported): what "Import the rest" starts after.
    pub(crate) files_skipped_first: usize,
    pub(crate) hit_depth_cap: bool,
    pub(crate) hit_entry_cap: bool,
    /// True only for a picker dialog the user dismissed. Distinct from "found nothing", which is
    /// a real answer about a real folder and reads very differently on screen.
    pub(crate) cancelled: bool,
}

pub(crate) fn is_hidden_name(name: &std::ffi::OsStr) -> bool {
    name.to_string_lossy().starts_with('.')
}

/// True when ANY component of the path is a dotfile/dot-directory.
///
/// Mirrors the engine's own rule (`canongraph/server.py`'s `_resolve_ingest_path`, which refuses
/// with `reason="hidden_path"`). Applied to a chosen DIRECTORY so that dropping `~/.config` does
/// not enqueue a hundred files the engine will refuse one by one — the wall of failures the brief
/// calls out. NOT applied to a chosen FILE: naming `~/.zshrc` explicitly deserves one clear
/// refusal from the engine, not silence from us.
pub(crate) fn has_hidden_component(path: &Path) -> bool {
    path.components()
        .any(|c| matches!(c, Component::Normal(name) if is_hidden_name(name)))
}

/// Turn the paths a drop or a picker produced into the files to ingest.
///
/// Pure w.r.t. Tauri — takes strings, touches the filesystem, returns a value — so the bounds and
/// the hidden-filtering are testable without a window, a dialog or a running engine.
pub(crate) fn expand_paths(inputs: &[String]) -> Expansion {
    expand_paths_bounded(inputs, WALK_MAX_DEPTH, WALK_MAX_FILES, WALK_MAX_ENTRIES)
}

/// Same walk, starting after the first `skip` files it finds (the walk order is sorted and
/// breadth-first, so for an unchanged folder "the first N" is the same N every time). This is how
/// "Import the rest" continues a folder that was cut at the file cap.
pub(crate) fn expand_paths_after(inputs: &[String], skip: usize) -> Expansion {
    expand_paths_skipping(inputs, WALK_MAX_DEPTH, WALK_MAX_FILES, WALK_MAX_ENTRIES, skip)
}

/// The walk, with its three bounds passed in.
///
/// Parameterised for the same reason `build_http_client` is: a bound whose only test is "build
/// something big enough to hit it" is a bound that gets tested once and then never again. With
/// the caps as arguments, each one is provable against a three-file directory.
pub(crate) fn expand_paths_bounded(
    inputs: &[String],
    max_depth: usize,
    max_files: usize,
    max_entries: usize,
) -> Expansion {
    expand_paths_skipping(inputs, max_depth, max_files, max_entries, 0)
}

pub(crate) fn expand_paths_skipping(
    inputs: &[String],
    max_depth: usize,
    max_files: usize,
    max_entries: usize,
    skip: usize,
) -> Expansion {
    expand_paths_checking(inputs, max_depth, max_files, max_entries, skip, &|_, meta| crate::watch::is_dataless(meta))
}

/// The walk, with the "is this file still in the cloud" check passed in (the real one is
/// `watch::is_dataless`; a test cannot make a File Provider placeholder, so it passes its own).
pub(crate) fn expand_paths_checking(
    inputs: &[String],
    max_depth: usize,
    max_files: usize,
    max_entries: usize,
    skip: usize,
    in_cloud: &dyn Fn(&Path, &std::fs::Metadata) -> bool,
) -> Expansion {
    // Files found inside folders, in walk order (named files are not counted against `skip`).
    let mut found: usize = 0;
    let mut out = Expansion::default();
    let mut seen: HashSet<String> = HashSet::new();
    let mut queue: VecDeque<(PathBuf, usize)> = VecDeque::new();

    for raw in inputs {
        if raw.is_empty() {
            continue;
        }
        let path = PathBuf::from(raw);
        match std::fs::metadata(&path) {
            Ok(meta) if meta.is_dir() => {
                if has_hidden_component(&path) {
                    out.hidden_skipped += 1;
                } else {
                    queue.push_back((path, 0));
                }
            }
            // A file (or anything else the user named directly) is passed through verbatim. We do
            // not second-guess it: the engine owns the "may I read this" decision, and duplicating
            // that judgement here would mean two places to keep in agreement.
            Ok(meta) => {
                if seen.insert(raw.clone()) {
                    if meta.is_file() && in_cloud(&path, &meta) {
                        out.cloud_only_files.push(raw.clone());
                    }
                    out.files.push(raw.clone());
                }
            }
            // Cannot stat it — hand it on anyway. The engine's refusal names the real problem
            // ("no such file"), which is more use than a client-side guess at what went wrong.
            Err(_) => {
                if seen.insert(raw.clone()) {
                    out.files.push(raw.clone());
                }
            }
        }
    }

    let mut entries_seen: usize = 0;
    'walk: while let Some((dir, depth)) = queue.pop_front() {
        let read = match std::fs::read_dir(&dir) {
            Ok(read) => read,
            Err(_) => {
                out.unreadable += 1;
                continue;
            }
        };
        out.folders_walked += 1;

        // Collected and SORTED before use. `read_dir` order is filesystem-dependent, so without
        // this the file cap would cut a large folder at a different, unreproducible place each
        // run — and the user would have no way to say which 500 of their 900 files arrived.
        let mut names: Vec<PathBuf> = Vec::new();
        for entry in read {
            entries_seen += 1;
            if entries_seen > max_entries {
                out.hit_entry_cap = true;
                break 'walk;
            }
            match entry {
                Ok(e) => names.push(e.path()),
                Err(_) => out.unreadable += 1,
            }
        }
        names.sort();

        for child in names {
            let Some(name) = child.file_name() else { continue };
            if is_hidden_name(name) {
                out.hidden_skipped += 1;
                continue;
            }
            // symlink_metadata, not metadata: this must describe the LINK, not its target.
            let meta = match std::fs::symlink_metadata(&child) {
                Ok(meta) => meta,
                Err(_) => {
                    out.unreadable += 1;
                    continue;
                }
            };
            if meta.file_type().is_symlink() {
                out.symlinks_skipped += 1;
                continue;
            }
            let lossy = name.to_string_lossy();
            if (meta.is_dir() && crate::watch::IGNORED_DIRS.iter().any(|d| lossy.as_ref() == *d))
                || (meta.is_file() && crate::watch::transient_name(&lossy))
            {
                out.ignored_skipped += 1;
                continue;
            }
            if meta.is_dir() {
                if depth + 1 > max_depth {
                    out.hit_depth_cap = true;
                    continue;
                }
                queue.push_back((child, depth + 1));
            } else if meta.is_file() {
                // A path we cannot spell as UTF-8 cannot be sent as JSON to the engine either;
                // `to_string_lossy` would hand it a name that does not open. Count it instead.
                match child.to_str() {
                    Some(s) => {
                        let s = s.to_string();
                        if seen.insert(s.clone()) {
                            found += 1;
                            if found <= skip {
                                out.files_skipped_first += 1;
                            } else if out.files.len() >= max_files {
                                // keep COUNTING: the person is told exactly how many were left out
                                out.hit_file_cap = true;
                                out.files_over_cap += 1;
                            } else {
                                if in_cloud(&child, &meta) {
                                    out.cloud_only_files.push(s.clone());
                                }
                                out.files.push(s);
                            }
                        }
                    }
                    None => out.unreadable += 1,
                }
            }
            // Anything else (fifo, socket, device) is deliberately dropped on the floor: handing
            // one to the engine is a read that never returns.
        }
    }

    out
}

/// Expand what a drop produced. The webview passes the path strings it was given and gets file
/// paths back — it never learns anything about the contents of any of them.
#[tauri::command]
pub(crate) async fn cg_expand_paths(paths: Vec<String>) -> Result<Expansion, String> {
    // Blocking filesystem work: off the async runtime's worker so a slow network volume cannot
    // stall the same runtime that is servicing `cg_call`.
    tauri::async_runtime::spawn_blocking(move || expand_paths(&paths))
        .await
        .map_err(|e| format!("could not read that folder: {e}"))
}

// ---- cg48: files that arrive as BYTES, not as a path ----------------------------------------------
//
// A drag from Outlook (an attachment), a browser's download bubble or a not-yet-downloaded cloud
// placeholder hands the webview a PROMISE: there is no file on disk yet, so the drop carries no
// path ("could not read a file path from it"). When the page gets the bytes anyway (HTML5
// `dataTransfer.files`) it passes them here once, and we write them into an import area the engine
// may read (inside the home folder, not hidden) and hand back the PATH - from there the file is
// imported exactly like any other. The page still never holds a filesystem permission.

/// Largest single file staged this way (it crosses the IPC boundary base64-encoded).
pub(crate) const STAGE_MAX_BYTES: usize = 150 * 1024 * 1024;
/// Staged copies older than this are removed on the next staging (or unstaging) call. cg48 fix
/// round (M11): a staged copy is PLAINTEXT outside the memory, so it lives no longer than needed -
/// the page removes it as soon as its import is done (`cg_unstage_import`), a redaction of the
/// document removes it (the engine scrubs `CG_IMPORT_STAGING` by content hash), and this sweep
/// catches what neither reached (a failed import nobody retried, an app quit mid-import).
const STAGE_KEEP: Duration = Duration::from_secs(24 * 3600);

/// The import area, under the app's data folder. Also handed to the engine (`CG_IMPORT_STAGING`)
/// so a redaction can scrub a staged copy of the document it removes.
pub(crate) fn staging_root(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    Ok(app
        .path()
        .app_data_dir()
        .map_err(|e| format!("could not locate the app's data folder: {e}"))?
        .join("import-staging"))
}

fn sweep_old_batches(root: &Path) {
    if let Ok(entries) = std::fs::read_dir(root) {
        let now = std::time::SystemTime::now();
        for e in entries.flatten() {
            let old = e
                .metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| now.duration_since(t).ok())
                .map(|d| d > STAGE_KEEP)
                .unwrap_or(false);
            if old {
                let _ = std::fs::remove_dir_all(e.path());
            }
        }
    }
}

/// PURE (filesystem reads only). The batch folder that holds `path`, when `path` is a file
/// staged by `stage_bytes` directly inside a batch folder of `root` - and None for anything
/// else (a path outside the import area, the area itself, a symlink, a deeper path), so the
/// page can never make Rust delete anything but a staged copy.
pub(crate) fn staged_batch_dir(root: &Path, path: &Path) -> Option<PathBuf> {
    let root = root.canonicalize().ok()?;
    let meta = std::fs::symlink_metadata(path).ok()?;
    if !meta.is_file() {
        return None;
    }
    let file = path.canonicalize().ok()?;
    let batch = file.parent()?;
    if batch.parent()? != root.as_path() {
        return None;
    }
    let name = batch.file_name()?.to_str()?;
    if name.len() != 16 || !name.chars().all(|c| c.is_ascii_hexdigit()) {
        return None;
    }
    Some(batch.to_path_buf())
}

/// Remove a staged copy once its import is done (the engine holds the bytes in the memory's vault).
#[tauri::command]
pub(crate) async fn cg_unstage_import(app: tauri::AppHandle, path: String) -> Result<bool, String> {
    let root = staging_root(&app)?;
    tauri::async_runtime::spawn_blocking(move || {
        let removed = match staged_batch_dir(&root, Path::new(&path)) {
            Some(batch) => std::fs::remove_dir_all(&batch).is_ok(),
            None => false,
        };
        sweep_old_batches(&root);
        removed
    })
    .await
    .map_err(|e| format!("could not remove the staged copy: {e}"))
}

/// PURE. A file name that is safe to create inside the staging folder: its last path component
/// only, no leading dot (the engine refuses hidden names), no control characters, bounded length.
pub(crate) fn staged_name(raw: &str) -> String {
    let last = raw.rsplit(['/', '\\']).next().unwrap_or("");
    let cleaned: String = last
        .chars()
        .filter(|c| !c.is_control() && *c != ':')
        .collect::<String>()
        .trim()
        .trim_start_matches('.')
        .trim()
        .chars()
        .take(120)
        .collect();
    if cleaned.is_empty() {
        "dropped-file".to_string()
    } else {
        cleaned
    }
}

fn stage_bytes(root: &Path, name: &str, bytes: &[u8]) -> Result<String, String> {
    if bytes.len() > STAGE_MAX_BYTES {
        return Err(format!(
            "that file is {} MB - more than a drop can carry in (limit {} MB). Save it to a folder and use Choose files",
            bytes.len() / (1024 * 1024),
            STAGE_MAX_BYTES / (1024 * 1024)
        ));
    }
    // Old batches first, best effort.
    sweep_old_batches(root);
    let batch: u64 = rand::thread_rng().gen();
    let dir = root.join(format!("{batch:016x}"));
    crate::private_fs::create_private_dir_all(&dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    let path = dir.join(staged_name(name));
    crate::private_fs::write_private(&path, bytes).map_err(|e| format!("could not save the dropped file: {e}"))?;
    Ok(path.to_string_lossy().into_owned())
}

/// Save a dropped file's bytes (base64) into the import area and return its path.
#[tauri::command]
pub(crate) async fn cg_stage_import(app: tauri::AppHandle, name: String, data_b64: String) -> Result<String, String> {
    use base64::Engine as _;
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(data_b64.as_bytes())
        .map_err(|e| format!("could not read the dropped file's data: {e}"))?;
    let root = staging_root(&app)?;
    tauri::async_runtime::spawn_blocking(move || {
        crate::private_fs::create_private_dir_all(&root).map_err(|e| format!("could not create {}: {e}", root.display()))?;
        stage_bytes(&root, &name, &bytes)
    })
    .await
    .map_err(|e| format!("could not save the dropped file: {e}"))?
}

/// Open the native "Choose files…" dialog and expand what comes back.
///
/// `blocking_pick_files` must not run on the main thread (it waits on the dialog's callback), so
/// this runs on a blocking worker — which is also where the walk belongs.
#[tauri::command]
pub(crate) async fn cg_pick_files(app: tauri::AppHandle) -> Result<Expansion, String> {
    let picked = tauri::async_runtime::spawn_blocking(move || {
        app.dialog()
            .file()
            .set_title("Add documents to CanonGraph")
            .blocking_pick_files()
    })
    .await
    .map_err(|e| format!("the file chooser could not be opened: {e}"))?;

    let Some(picked) = picked else {
        // Dismissed. Not an error, and not an empty result either — saying "no files found" to
        // someone who pressed Cancel is a small lie the UI would have to un-say.
        return Ok(Expansion { cancelled: true, ..Expansion::default() });
    };

    let paths: Vec<String> = picked
        .into_iter()
        .filter_map(|p| p.into_path().ok())
        .filter_map(|p| p.to_str().map(|s| s.to_string()))
        .collect();
    Ok(expand_paths(&paths))
}

// ---- 2.3: import a whole folder ---------------------------------------------------------------
//
// "Add a folder…" (and ⌘O, and a folder dropped on the Import button) goes through here: every
// chosen folder is checked against the SAME rules a watched folder is (`validate_watch_root` — no
// home folder or its ancestors, nothing hidden, no ~/Library outside the cloud drives), then walked
// with the bounded walk above. The page gets a per-folder summary to show BEFORE anything is
// queued; it still never learns a byte of any file.

/// One chosen folder, walked.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct FolderScan {
    /// The canonical folder path (what `cg_watch_add` is later given for "keep in sync").
    pub(crate) path: String,
    /// `~/…` for display.
    pub(crate) display: String,
    pub(crate) expansion: Expansion,
}

#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct FolderRefusal {
    pub(crate) path: String,
    pub(crate) reason: String,
}

#[derive(Debug, Default, Clone, PartialEq, serde::Serialize)]
pub(crate) struct FolderPick {
    pub(crate) cancelled: bool,
    pub(crate) folders: Vec<FolderScan>,
    pub(crate) refused: Vec<FolderRefusal>,
}

fn tilde(path: &Path, home: &Path) -> String {
    match path.strip_prefix(home) {
        Ok(rel) if rel.as_os_str().is_empty() => "~".to_string(),
        Ok(rel) => format!("~/{}", rel.display()),
        Err(_) => path.display().to_string(),
    }
}

/// Validate and walk each folder. Pure w.r.t. Tauri (takes the home folder) so the refusals are
/// testable against temp directories.
pub(crate) fn scan_folders(inputs: &[String], home: &Path) -> FolderPick {
    scan_folders_after(inputs, home, 0)
}

/// `scan_folders`, each folder starting after its first `skip` files ("Import the rest").
pub(crate) fn scan_folders_after(inputs: &[String], home: &Path, skip: usize) -> FolderPick {
    let home_c = std::fs::canonicalize(home).unwrap_or_else(|_| home.to_path_buf());
    let mut out = FolderPick::default();
    let mut seen: HashSet<PathBuf> = HashSet::new();
    for raw in inputs {
        match crate::watch::validate_watch_root(Path::new(raw), home) {
            Ok(root) => {
                if !seen.insert(root.clone()) {
                    continue;
                }
                let Some(s) = root.to_str() else {
                    out.refused.push(FolderRefusal { path: raw.clone(), reason: "that folder's name cannot be read".into() });
                    continue;
                };
                out.folders.push(FolderScan {
                    path: s.to_string(),
                    display: tilde(&root, &home_c),
                    expansion: expand_paths_after(&[s.to_string()], skip),
                });
            }
            Err(reason) => out.refused.push(FolderRefusal { path: raw.clone(), reason }),
        }
    }
    out
}

fn home_folder() -> Result<PathBuf, String> {
    std::env::var_os("HOME").map(PathBuf::from).ok_or_else(|| "no home folder".to_string())
}

/// Walk folders the page already names (a folder dropped on the Import button).
#[tauri::command]
pub(crate) async fn cg_scan_folders(paths: Vec<String>, skip: Option<usize>) -> Result<FolderPick, String> {
    let home = home_folder()?;
    tauri::async_runtime::spawn_blocking(move || scan_folders_after(&paths, &home, skip.unwrap_or(0)))
        .await
        .map_err(|e| format!("could not read that folder: {e}"))
}

/// "Add a folder…": the native folder chooser (several folders allowed), then the same scan.
#[tauri::command]
pub(crate) async fn cg_pick_folder(app: tauri::AppHandle) -> Result<FolderPick, String> {
    let picked = tauri::async_runtime::spawn_blocking(move || {
        app.dialog().file().set_title("Import folders into CanonGraph").blocking_pick_folders()
    })
    .await
    .map_err(|e| format!("the folder chooser could not be opened: {e}"))?;
    let Some(picked) = picked else {
        return Ok(FolderPick { cancelled: true, ..FolderPick::default() });
    };
    let paths: Vec<String> = picked
        .into_iter()
        .filter_map(|p| p.into_path().ok())
        .filter_map(|p| p.to_str().map(|s| s.to_string()))
        .collect();
    let home = home_folder()?;
    tauri::async_runtime::spawn_blocking(move || scan_folders(&paths, &home))
        .await
        .map_err(|e| format!("could not read that folder: {e}"))
}

#[cfg(test)]
mod folders {
    use super::scan_folders;
    use std::path::PathBuf;

    fn tmp(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-folders-{}-{tag}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        std::fs::canonicalize(&d).unwrap()
    }
    fn touch(p: PathBuf) {
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, b"x").unwrap();
    }

    #[test]
    fn a_project_folder_is_walked_with_the_watchers_ignore_rules() {
        let home = tmp("walk");
        let proj = home.join("Projects/Harbor");
        touch(proj.join("memo.md"));
        touch(proj.join("q3/board.pdf"));
        touch(proj.join("node_modules/x/readme.md"));
        touch(proj.join("build/out.txt"));
        touch(proj.join("draft.docx.crdownload"));
        touch(proj.join("~$lock.docx"));
        touch(proj.join(".git/HEAD"));
        let r = scan_folders(&[proj.to_str().unwrap().to_string()], &home);
        assert!(r.refused.is_empty(), "{:?}", r.refused);
        assert_eq!(r.folders.len(), 1);
        let f = &r.folders[0];
        assert_eq!(f.display, "~/Projects/Harbor");
        let mut files: Vec<String> = f.expansion.files.iter().map(|p| p.rsplit('/').next().unwrap().to_string()).collect();
        files.sort();
        assert_eq!(files, vec!["board.pdf", "memo.md"]);
        // node_modules, build, the partial download and the Office lock file
        assert_eq!(f.expansion.ignored_skipped, 4);
        assert_eq!(f.expansion.hidden_skipped, 1);
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn the_home_folder_hidden_folders_library_files_and_outside_paths_are_refused() {
        let home = tmp("refuse");
        touch(home.join(".config/app/a.md"));
        touch(home.join("Library/Caches/x.md"));
        touch(home.join("notes/a.md"));
        let outside = tmp("outside");
        let inputs: Vec<String> = [
            home.clone(),
            home.join(".config"),
            home.join("Library/Caches"),
            home.join("notes/a.md"),
            outside.clone(),
            PathBuf::from("relative/path"),
            home.join("does-not-exist"),
        ]
        .iter()
        .map(|p| p.to_str().unwrap().to_string())
        .collect();
        let r = scan_folders(&inputs, &home);
        assert!(r.folders.is_empty(), "{:?}", r.folders);
        assert_eq!(r.refused.len(), inputs.len());
        assert!(r.refused[0].reason.contains("whole home folder"));
        assert!(r.refused[1].reason.contains("hidden"));
        assert!(r.refused[2].reason.contains("Library"));
        assert!(r.refused[3].reason.contains("not a folder"));
        assert!(r.refused[4].reason.contains("inside your home folder"));
        let _ = std::fs::remove_dir_all(&home);
        let _ = std::fs::remove_dir_all(&outside);
    }

    #[test]
    fn the_same_folder_twice_is_scanned_once() {
        let home = tmp("dup");
        touch(home.join("p/a.md"));
        let p = home.join("p").to_str().unwrap().to_string();
        let r = scan_folders(&[p.clone(), format!("{p}/"), p], &home);
        assert_eq!(r.folders.len(), 1);
        let _ = std::fs::remove_dir_all(&home);
    }
}

/// Folder expansion (I12), against a real filesystem.
///
/// These run against real directories in the OS temp dir rather than a mocked `read_dir`, because
/// every property under test — what a dot-directory is, whether a symlink is followed, what
/// `is_file` excludes — is a property of the filesystem, not of our code's idea of one.
#[cfg(test)]
mod walk {
    use super::{expand_paths, expand_paths_bounded, expand_paths_checking, expand_paths_skipping, WALK_MAX_DEPTH, WALK_MAX_ENTRIES, WALK_MAX_FILES};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT: AtomicUsize = AtomicUsize::new(0);

    /// A temp directory that removes itself. No `tempfile` dependency is added for this: the
    /// crate ships to end users, and a dev-dependency that only exists to make five tests three
    /// lines shorter is not worth a new supply-chain edge.
    struct Tmp(PathBuf);

    impl Tmp {
        fn new() -> Tmp {
            let n = NEXT.fetch_add(1, Ordering::SeqCst);
            let dir = std::env::temp_dir()
                .join(format!("cg-walk-{}-{}", std::process::id(), n));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).expect("could not create the test directory");
            Tmp(dir)
        }

        fn path(&self) -> &Path {
            &self.0
        }

        fn arg(&self) -> Vec<String> {
            vec![self.0.to_str().unwrap().to_string()]
        }

        /// Create `rel` as a file (making its parents), with trivial contents.
        fn file(&self, rel: &str) -> PathBuf {
            let p = self.0.join(rel);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, b"x").unwrap();
            p
        }
    }

    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// Every returned path, as a set of names relative to the temp root — the assertions are
    /// about WHICH files came back, so comparing absolute strings would only add noise.
    fn names(root: &Path, found: &[String]) -> Vec<String> {
        let mut v: Vec<String> = found
            .iter()
            .map(|f| {
                Path::new(f)
                    .strip_prefix(root)
                    .map(|p| p.to_string_lossy().replace('\\', "/"))
                    .unwrap_or_else(|_| f.clone())
            })
            .collect();
        v.sort();
        v
    }

    #[test]
    fn a_folder_becomes_the_files_inside_it() {
        // The whole point of I12: before this, this input produced one row reading
        // "This is a folder, not a file — drop the files inside it instead."
        let tmp = Tmp::new();
        tmp.file("a.md");
        tmp.file("notes/b.txt");
        tmp.file("notes/deeper/c.pdf");

        let got = expand_paths(&tmp.arg());
        assert_eq!(names(tmp.path(), &got.files), vec!["a.md", "notes/b.txt", "notes/deeper/c.pdf"]);
        assert_eq!(got.folders_walked, 3, "expected the root plus two subfolders");
        assert!(!got.hit_file_cap && !got.hit_depth_cap && !got.hit_entry_cap);
    }

    #[test]
    fn hidden_entries_are_skipped_rather_than_sent_to_be_refused() {
        // The brief's explicit constraint. `ingest_file` refuses a hidden path structurally
        // (`reason="hidden_path"`), so a repo folder walked naively would produce one failure row
        // per object in .git — hundreds of red rows for a folder with three documents in it.
        let tmp = Tmp::new();
        tmp.file("README.md");
        tmp.file(".git/config");
        tmp.file(".git/objects/ab/cdef");
        tmp.file(".DS_Store");
        tmp.file("src/.env");

        let got = expand_paths(&tmp.arg());
        assert_eq!(names(tmp.path(), &got.files), vec!["README.md"]);
        // `.git` and `.DS_Store` at the root, `.env` inside src — the .git CONTENTS are never
        // even looked at, which is the difference between skipping and filtering afterwards.
        assert_eq!(got.hidden_skipped, 3);
        assert_eq!(got.folders_walked, 2, "the walk must not descend into .git");
    }

    #[test]
    fn a_hidden_folder_named_directly_is_not_walked_either() {
        // Dropping ~/.config would otherwise enqueue every (non-hidden) file under it, each of
        // which the engine refuses because an ANCESTOR is hidden — the same wall, one level up.
        let tmp = Tmp::new();
        let hidden = tmp.path().join(".config");
        std::fs::create_dir_all(hidden.join("app")).unwrap();
        std::fs::write(hidden.join("app/settings.toml"), b"x").unwrap();

        let got = expand_paths(&[hidden.to_str().unwrap().to_string()]);
        assert!(got.files.is_empty(), "walked into a hidden folder: {:?}", got.files);
        assert_eq!(got.hidden_skipped, 1);
        assert_eq!(got.folders_walked, 0);
    }

    #[test]
    fn a_file_named_directly_is_passed_through_even_when_hidden() {
        // The deliberate asymmetry. Someone who picks `.zshrc` by name gets ONE clear refusal
        // from the engine; swallowing it here would be a silent no-op on an explicit action.
        let tmp = Tmp::new();
        let dotfile = tmp.file(".zshrc");
        let got = expand_paths(&[dotfile.to_str().unwrap().to_string()]);
        assert_eq!(got.files, vec![dotfile.to_str().unwrap().to_string()]);
        assert_eq!(got.hidden_skipped, 0);
    }

    #[test]
    fn a_path_that_does_not_exist_is_handed_on_rather_than_dropped() {
        // The engine's "no such file" names the real problem; a client-side guess would not.
        let missing = "/nope/definitely/not/here.md".to_string();
        let got = expand_paths(&[missing.clone()]);
        assert_eq!(got.files, vec![missing]);
    }

    #[test]
    fn the_depth_bound_stops_the_descent() {
        let tmp = Tmp::new();
        tmp.file("l1/f.md");
        tmp.file("l1/l2/f.md");
        tmp.file("l1/l2/l3/f.md");

        // The bound counts DIRECTORY LEVELS BELOW the folder the user chose: the chosen folder is
        // depth 0, so max_depth = 1 reaches into `l1` and stops there.
        let got = expand_paths_bounded(&tmp.arg(), 1, 100, 10_000);
        assert_eq!(names(tmp.path(), &got.files), vec!["l1/f.md"]);
        assert!(got.hit_depth_cap, "the walk went past the depth bound without saying so");

        // …and one level deeper reaches exactly one level deeper. Pinning both sides is what
        // makes this a test of the bound rather than of a single arbitrary number.
        let deeper = expand_paths_bounded(&tmp.arg(), 2, 100, 10_000);
        assert_eq!(names(tmp.path(), &deeper.files), vec!["l1/f.md", "l1/l2/f.md"]);
    }

    #[test]
    fn the_shipped_depth_constant_is_the_one_actually_wired_in() {
        // The bound-injection above is what makes the other cap tests cheap; this is the test
        // that keeps it honest, by driving the REAL entry point past the REAL constant.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): changed `expand_paths` to call
        // `expand_paths_bounded(inputs, WALK_MAX_DEPTH + 3, ...)` — the tree is then walked to the
        // bottom, `files.len()` comes back as WALK_MAX_DEPTH + 1 and `hit_depth_cap` is false.
        // (Changing the CONSTANT alone does not break this, because the tree below is built from
        // the same constant. That is what the assertion just under here is for.)
        assert!(
            (2..=12).contains(&WALK_MAX_DEPTH),
            "WALK_MAX_DEPTH is {WALK_MAX_DEPTH} — outside the range that is actually a bound. \
             Too small and an ordinary nested research folder loses files; too large and a \
             mis-dropped home directory is walked to the bottom, which is the hang this exists \
             to prevent."
        );
        let tmp = Tmp::new();
        let mut rel = String::new();
        for i in 0..=WALK_MAX_DEPTH {
            rel.push_str(&format!("d{i}/"));
            tmp.file(&format!("{rel}f.md"));
        }
        let got = expand_paths(&tmp.arg());
        // d0..d{WALK_MAX_DEPTH} exist (one level too many); files down to level WALK_MAX_DEPTH
        // come back and the last one does not.
        assert_eq!(
            got.files.len(),
            WALK_MAX_DEPTH,
            "expected one file per level down to WALK_MAX_DEPTH, got {:?}",
            got.files
        );
        assert!(got.hit_depth_cap);
    }

    #[test]
    fn the_file_bound_caps_what_is_enqueued_and_says_so() {
        let tmp = Tmp::new();
        for i in 0..7 {
            tmp.file(&format!("f{i}.md"));
        }
        let got = expand_paths_bounded(&tmp.arg(), 6, 3, 10_000);
        assert_eq!(got.files.len(), 3);
        assert!(got.hit_file_cap, "the file cap fired without reporting itself");
        // Sorted, so WHICH three is reproducible rather than filesystem-order roulette.
        assert_eq!(names(tmp.path(), &got.files), vec!["f0.md", "f1.md", "f2.md"]);
        // cg147: the files past the cap are COUNTED, so the page can say how many were left out.
        assert_eq!(got.files_over_cap, 4);
    }

    #[test]
    fn import_the_rest_starts_after_the_files_already_taken() {
        let tmp = Tmp::new();
        for i in 0..7 {
            tmp.file(&format!("f{i}.md"));
        }
        let first = expand_paths_skipping(&tmp.arg(), 6, 3, 10_000, 0);
        let rest = expand_paths_skipping(&tmp.arg(), 6, 3, 10_000, first.files.len());
        assert_eq!(names(tmp.path(), &rest.files), vec!["f3.md", "f4.md", "f5.md"]);
        assert_eq!(rest.files_skipped_first, 3);
        assert_eq!(rest.files_over_cap, 1);
        let last = expand_paths_skipping(&tmp.arg(), 6, 3, 10_000, 6);
        assert_eq!(names(tmp.path(), &last.files), vec!["f6.md"]);
        assert!(!last.hit_file_cap, "the final slice is complete");
        assert_eq!(first.files.len() + rest.files.len() + last.files.len(), 7);
    }

    #[test]
    fn the_shipped_file_bound_takes_a_data_room_in_one_drop() {
        assert!(WALK_MAX_FILES >= 5_000, "a data room is thousands of files");
        assert!(WALK_MAX_ENTRIES >= WALK_MAX_FILES * 10, "the entry bound must not cut before the file bound");
    }

    #[test]
    fn the_entry_bound_stops_a_wide_walk_the_file_bound_would_not() {
        // The cap the file bound cannot provide: these entries are all SKIPPED, so `files` never
        // grows and `hit_file_cap` never fires — without an entry bound this walk is unbounded in
        // cost while being bounded in output.
        let tmp = Tmp::new();
        for i in 0..8 {
            tmp.file(&format!(".hidden{i}"));
        }
        tmp.file("real.md");
        let got = expand_paths_bounded(&tmp.arg(), 6, 500, 4);
        assert!(got.hit_entry_cap, "the entry cap never fired");
        assert!(!got.hit_file_cap);
        assert!(got.files.len() <= 1, "walked past the entry cap: {:?}", got.files);
    }

    #[test]
    fn files_still_in_the_cloud_are_named_and_still_imported() {
        // A File Provider placeholder cannot be made in a test, so the check is passed in; the
        // shipped check is `watch::is_dataless` (the watcher's own), wired in `expand_paths_skipping`.
        let tmp = Tmp::new();
        tmp.file("here.md");
        tmp.file("sub/cloud-a.pdf");
        tmp.file("cloud-b.docx");
        let in_cloud = |p: &Path, _m: &std::fs::Metadata| p.file_name().map_or(false, |n| n.to_string_lossy().starts_with("cloud-"));
        let got = expand_paths_checking(&tmp.arg(), WALK_MAX_DEPTH, WALK_MAX_FILES, WALK_MAX_ENTRIES, 0, &in_cloud);
        assert_eq!(got.files.len(), 3, "a cloud file must still be handed on: {:?}", got.files);
        assert_eq!(names(tmp.path(), &got.cloud_only_files), vec!["cloud-b.docx", "sub/cloud-a.pdf"]);
    }

    #[test]
    fn a_file_named_directly_is_checked_too_and_left_out_files_are_not_counted() {
        let tmp = Tmp::new();
        let a = tmp.file("cloud-a.md");
        tmp.file("cloud-b.md");
        tmp.file("cloud-c.md");
        let in_cloud = |p: &Path, _m: &std::fs::Metadata| p.file_name().map_or(false, |n| n.to_string_lossy().starts_with("cloud-"));
        let named = expand_paths_checking(&[a.to_str().unwrap().to_string()], WALK_MAX_DEPTH, WALK_MAX_FILES, WALK_MAX_ENTRIES, 0, &in_cloud);
        assert_eq!(named.cloud_only_files.len(), 1);
        // only what is returned for import is counted: with a cap of 2 the third file is left out
        let capped = expand_paths_checking(&tmp.arg(), WALK_MAX_DEPTH, 2, WALK_MAX_ENTRIES, 0, &in_cloud);
        assert_eq!(capped.files.len(), 2);
        assert_eq!(capped.cloud_only_files.len(), 2);
    }

    #[test]
    fn ordinary_files_on_this_disk_are_not_reported_as_cloud_only() {
        let tmp = Tmp::new();
        tmp.file("a.md");
        tmp.file("b/c.md");
        let got = expand_paths(&tmp.arg());
        assert_eq!(got.files.len(), 2);
        assert!(got.cloud_only_files.is_empty(), "{:?}", got.cloud_only_files);
    }

    #[test]
    fn the_same_file_reached_two_ways_is_enqueued_once() {
        // Dropping a folder AND one of its files is an ordinary mis-drag. Two queue rows for one
        // path would be two ingests of the same bytes.
        let tmp = Tmp::new();
        let f = tmp.file("a.md");
        let got = expand_paths(&[
            f.to_str().unwrap().to_string(),
            tmp.path().to_str().unwrap().to_string(),
        ]);
        assert_eq!(got.files.len(), 1, "the same path came back twice: {:?}", got.files);
    }

    #[cfg(unix)]
    #[test]
    fn a_symlink_is_never_followed() {
        // A link back to an ancestor is an infinite walk, and a link OUT of the chosen tree is a
        // path the user did not choose. Both are refused by not following any symlink at all.
        let tmp = Tmp::new();
        tmp.file("real.md");
        std::os::unix::fs::symlink(tmp.path(), tmp.path().join("loop")).unwrap();

        let got = expand_paths(&tmp.arg());
        assert_eq!(names(tmp.path(), &got.files), vec!["real.md"]);
        assert_eq!(got.symlinks_skipped, 1);
    }

    #[test]
    fn an_empty_folder_is_a_real_answer_not_a_cancellation() {
        // `cancelled` is set ONLY by a dismissed picker. The UI branches on it to choose between
        // saying nothing and saying "no files in that folder", so conflating the two here would
        // make a real empty folder look like the button did nothing.
        let tmp = Tmp::new();
        let got = expand_paths(&tmp.arg());
        assert!(got.files.is_empty());
        assert!(!got.cancelled);
        assert_eq!(got.folders_walked, 1);
    }
}

#[cfg(test)]
mod stage {
    use super::*;

    #[test]
    fn staged_names_cannot_escape_or_hide() {
        assert_eq!(staged_name("../../etc/passwd"), "passwd");
        assert_eq!(staged_name("C:\\Users\\x\\Offer letter.pdf"), "Offer letter.pdf");
        assert_eq!(staged_name(".hidden.docx"), "hidden.docx");
        assert_eq!(staged_name("..."), "dropped-file");
        assert_eq!(staged_name(""), "dropped-file");
        assert_eq!(staged_name("a\u{0}b.txt"), "ab.txt");
        assert_eq!(staged_name(&"x".repeat(500)).chars().count(), 120);
    }

    #[test]
    fn staged_bytes_land_in_a_fresh_folder_and_are_bounded() {
        let root = std::env::temp_dir().join(format!("cg48-stage-{}", rand::thread_rng().gen::<u32>()));
        std::fs::create_dir_all(&root).unwrap();
        let a = stage_bytes(&root, "memo.txt", b"hello").unwrap();
        let b = stage_bytes(&root, "memo.txt", b"again").unwrap();
        assert_ne!(a, b, "two drops of the same name must not overwrite each other");
        assert_eq!(std::fs::read(&a).unwrap(), b"hello");
        assert!(a.starts_with(root.to_str().unwrap()));
        let big = vec![0u8; STAGE_MAX_BYTES + 1];
        assert!(stage_bytes(&root, "big.bin", &big).is_err());
        std::fs::remove_dir_all(&root).ok();
    }

    #[test]
    fn only_a_staged_copy_can_be_unstaged() {
        let root = std::env::temp_dir().join(format!("cg48-unstage-{}", rand::thread_rng().gen::<u32>()));
        std::fs::create_dir_all(&root).unwrap();
        let a = stage_bytes(&root, "Fictional memo.txt", b"hello").unwrap();
        let batch = staged_batch_dir(&root, Path::new(&a)).expect("a staged copy is recognised");
        assert_eq!(batch, Path::new(&a).canonicalize().unwrap().parent().unwrap());
        // the area itself, a batch folder, a path outside, a missing file: never
        assert!(staged_batch_dir(&root, &root).is_none());
        assert!(staged_batch_dir(&root, &batch).is_none());
        let outside = std::env::temp_dir().join(format!("cg48-outside-{}.txt", rand::thread_rng().gen::<u32>()));
        std::fs::write(&outside, b"x").unwrap();
        assert!(staged_batch_dir(&root, &outside).is_none());
        assert!(staged_batch_dir(&root, &root.join("0000000000000000/missing.txt")).is_none());
        // a deeper path inside a batch, or a non-batch folder name
        let odd = root.join("not-a-batch");
        std::fs::create_dir_all(&odd).unwrap();
        std::fs::write(odd.join("x.txt"), b"x").unwrap();
        assert!(staged_batch_dir(&root, &odd.join("x.txt")).is_none());
        // a symlink inside a batch pointing outside is not a staged copy
        #[cfg(unix)]
        {
            let link = batch.join("link.txt");
            std::os::unix::fs::symlink(&outside, &link).unwrap();
            assert!(staged_batch_dir(&root, &link).is_none());
        }
        std::fs::remove_dir_all(&batch).unwrap();
        assert!(!Path::new(&a).exists());
        std::fs::remove_file(&outside).ok();
        std::fs::remove_dir_all(&root).ok();
    }

    #[cfg(unix)]
    #[test]
    fn staged_copies_are_private() {
        use std::os::unix::fs::PermissionsExt;
        let mode = |p: &std::path::Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        let root = std::env::temp_dir().join(format!("cg106-stage-{}", rand::thread_rng().gen::<u32>()));
        crate::private_fs::create_private_dir_all(&root).unwrap();
        let p = std::path::PathBuf::from(stage_bytes(&root, "memo.txt", b"hello").unwrap());
        assert_eq!(mode(&root), 0o700);
        assert_eq!(mode(p.parent().unwrap()), 0o700, "the batch folder");
        assert_eq!(mode(&p), 0o600, "the staged file");
        std::fs::remove_dir_all(&root).ok();
    }
}
