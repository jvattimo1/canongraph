//! "Try it with sample data": where the bundled sample corpus lives on disk.
//!
//! The corpus ships as a Tauri RESOURCE (`sample/`, see tauri.conf.json) so the app can import it
//! through the engine's normal `ingest_file` route — the path that parses structure, keeps the
//! bytes for "open the original", and turns a CSV into a real queryable table.
//!
//! `ingest_file` only reads inside CG_INGEST_ROOTS (default: the user's home) — a security boundary
//! this must not widen — and the app bundle lives in /Applications. So the command COPIES the one
//! requested file from the bundle into the app's own data folder
//! (~/Library/Application Support/<identifier>/sample/, inside home and not hidden) and returns that
//! path, which the webview hands to `cg_call` like any dropped file's.
//!
//! It is an ALLOWLIST lookup, not a path join on caller input: only the seven bundled names are
//! accepted, so no argument can reach outside the resource directory or write anywhere else. The
//! webview still cannot resolve or write paths itself (no `core:path`/fs grant — see
//! capabilities/main.toml).

use tauri::Manager;

/// The bundled corpus — keep in sync with desktop/app/src/lib/tutorial/sample/.
pub(crate) const SAMPLE_FILES: &[&str] = &[
    "Board Minutes - Q2 2026.md",
    "Commercial DD - Market Summary.md",
    "Customer Call - Meridian Freight.txt",
    "Customer Revenue - FY2026.csv",
    "Harbor Analytics - Management Overview.md",
    "Leadership Update - July 2026.md",
    "Tech DD - Platform Findings.md",
];

pub(crate) fn is_sample_name(name: &str) -> bool {
    SAMPLE_FILES.contains(&name)
}

#[tauri::command]
pub(crate) fn cg_sample_path(app: tauri::AppHandle, name: String) -> Result<String, String> {
    if !is_sample_name(&name) {
        return Err("not a bundled sample file".into());
    }
    let bundled = app
        .path()
        .resolve(format!("sample/{name}"), tauri::path::BaseDirectory::Resource)
        .map_err(|e| format!("could not locate the bundled sample: {e}"))?;
    if !bundled.is_file() {
        return Err(format!("the sample file is missing from this app (expected it at {})", bundled.display()));
    }
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("could not locate the app's data folder: {e}"))?
        .join("sample");
    std::fs::create_dir_all(&dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    let copy = dir.join(&name);
    std::fs::copy(&bundled, &copy).map_err(|e| format!("could not copy the sample file: {e}"))?;
    Ok(copy.to_string_lossy().into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_bundled_names_are_accepted() {
        assert!(is_sample_name("Customer Revenue - FY2026.csv"));
        for bad in ["../engine/cg-sidecar", "/etc/passwd", "sample/Board Minutes - Q2 2026.md", "", "Customer Revenue - FY2026.csv/.."] {
            assert!(!is_sample_name(bad), "{bad:?} must be refused");
        }
    }

    #[test]
    fn the_allowlist_matches_the_bundled_directory() {
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../app/src/lib/tutorial/sample");
        let mut on_disk: Vec<String> = std::fs::read_dir(&dir)
            .expect("sample dir")
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        on_disk.sort();
        let mut listed: Vec<String> = SAMPLE_FILES.iter().map(|s| s.to_string()).collect();
        listed.sort();
        assert_eq!(on_disk, listed);
    }
}
