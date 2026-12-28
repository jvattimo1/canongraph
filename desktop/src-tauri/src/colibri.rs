// The EXPERIMENTAL second runtime (Track C): Colibri — a pure-C MoE engine that streams experts
// from disk, so a model larger than RAM runs at ~1–10 tok/s. Opt-in, overnight batch only.
//
// WHY IT IS FETCHED, NOT BUNDLED. A second runtime is a second packaging surface, and this project
// has shipped six frozen-only bugs. Colibri stays OUT of the .app: nothing in tauri.conf.json,
// nothing in desktop/build.sh. When the user opts in, Rust downloads ONE pinned release archive
// through the same `models::download_file` path the models use — sha256 verified as it streams —
// and unpacks it under `<models dir>/runtimes/`. Deleting that directory uninstalls it.
//
// THE PIN. Upstream is github.com/JustVugg/colibri (Apache-2.0; github.com/pmfs1/colibri is a
// fork of it). The archive digest below is the one GitHub's release API reports for the asset,
// re-hashed locally on 2026-09-26; a moved tag or a swapped asset fails verification.
//
// THE CAVEAT THAT IS NOT OURS TO FIX. Colibri's engine is C, but its `coli` launcher and its
// OpenAI-compatible gateway (`openai_server.py`) are Python (stdlib only) and REQUIRE 3.10+
// (`@dataclass(slots=True)`; pyproject says `requires-python >= 3.10`). MEASURED on this Mac:
// `/usr/bin/python3` (Command Line Tools) is 3.9.6 and dies at import. So a stock Mac cannot run
// Colibri without a newer Python installed — a hard dependency this app does not ship. Every
// candidate is version-checked; `/usr/bin/python3` is only tried when `xcode-select -p` says the
// tools are there (otherwise calling it pops an installer dialog).

use crate::models::{self, DlError};
use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;

pub const VERSION: &str = "v1.12.1";
pub const ARCHIVE_URL: &str =
    "https://github.com/JustVugg/colibri/releases/download/v1.12.1/colibri-v1.12.1-macos-arm64.tar.gz";
pub const ARCHIVE_SHA256: &str = "4fdd66ba095452dbf596cccec97285cf5b20258aec9d15789f1c9180bf13de49";
pub const ARCHIVE_SIZE: u64 = 2_106_497;
pub const LICENSE: &str = "Apache-2.0";

// THE SECOND THING THE RELEASE DOES NOT SAY. MEASURED: the macOS arm64 engines in the v1.12.1
// archive are linked against `/opt/homebrew/opt/libomp/lib/libomp.dylib` — an ABSOLUTE Homebrew
// path. On a Mac without `brew install libomp` every engine dies at load ("Library not loaded").
// An older libomp is not enough either (sklearn's wheel copy lacks `___kmpc_dispatch_deinit`,
// LLVM 19+). So the installer also fetches ONE pinned OpenMP runtime — conda-forge's
// llvm-openmp 23.1.2 (Apache-2.0 WITH LLVM-exception), sha256 from anaconda.org and re-hashed
// locally — unpacks its `lib/` next to the engines, and the runtime is started with
// DYLD_FALLBACK_LIBRARY_PATH pointing there (dyld's fallback is consulted exactly when the
// absolute path is missing; a Mac that HAS Homebrew's libomp keeps using it).
pub const OMP_URL: &str =
    "https://api.anaconda.org/download/conda-forge/llvm-openmp/23.1.2/osx-arm64/llvm-openmp-23.1.2-hdb3d66b_0.conda";
pub const OMP_SHA256: &str = "f9aea67117079c00b9663ee0bbca7e5409dbe94625c34e68881ce2c97c3d47c9";
pub const OMP_SIZE: u64 = 287_714;
pub const OMP_LICENSE: &str = "Apache-2.0 WITH LLVM-exception";

pub fn runtimes_dir(models_dir: &Path) -> PathBuf {
    models_dir.join("runtimes")
}
pub fn install_dir(models_dir: &Path) -> PathBuf {
    runtimes_dir(models_dir).join(format!("colibri-{VERSION}"))
}

/// The `coli` launcher of the installed runtime — `CG_COLIBRI_DIR` overrides for development.
pub fn launcher(models_dir: &Path) -> PathBuf {
    if let Ok(d) = std::env::var("CG_COLIBRI_DIR") {
        if !d.is_empty() {
            return PathBuf::from(d).join("coli");
        }
    }
    install_dir(models_dir).join("coli")
}

pub fn installed(models_dir: &Path) -> bool {
    let l = launcher(models_dir);
    l.is_file() && l.parent().map(|p| p.join("openai_server.py").is_file()).unwrap_or(false)
}

/// Where the pinned OpenMP runtime lives: `<runtime>/omp/lib`.
pub fn omp_dir(models_dir: &Path) -> PathBuf {
    launcher(models_dir).parent().map(|p| p.join("omp").join("lib")).unwrap_or_default()
}

/// Extra environment for `coli serve` (and so for the engine it spawns).
pub fn serve_env(models_dir: &Path) -> Vec<(String, String)> {
    let d = omp_dir(models_dir);
    if d.join("libomp.dylib").is_file() {
        vec![("DYLD_FALLBACK_LIBRARY_PATH".into(), d.display().to_string())]
    } else {
        Vec::new()
    }
}

/// A python3 that will actually run, or None. `CG_COLIBRI_PYTHON` first; then Homebrew / python.org
/// locations; `/usr/bin/python3` only when the Command Line Tools are installed (see module note).
pub fn find_python3() -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(p) = std::env::var("CG_COLIBRI_PYTHON") {
        if !p.is_empty() {
            candidates.push(PathBuf::from(p));
        }
    }
    for c in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"] {
        candidates.push(PathBuf::from(c));
    }
    let clt = std::process::Command::new("/usr/bin/xcode-select")
        .arg("-p")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false);
    if clt {
        candidates.push(PathBuf::from("/usr/bin/python3"));
    }
    candidates.into_iter().find(|p| p.is_file() && python_version(p).is_some_and(new_enough))
}

pub const MIN_PYTHON: (u32, u32) = (3, 10);

pub fn new_enough(v: (u32, u32)) -> bool {
    v >= MIN_PYTHON
}

/// "3.9" / "3.13" as printed by the probe below → (major, minor).
pub fn parse_py_version(s: &str) -> Option<(u32, u32)> {
    let (a, b) = s.trim().split_once('.')?;
    Some((a.parse().ok()?, b.parse().ok()?))
}

fn python_version(p: &Path) -> Option<(u32, u32)> {
    let out = std::process::Command::new(p)
        .args(["-c", "import sys; print('%d.%d' % sys.version_info[:2])"])
        .output()
        .ok()?;
    out.status.success().then(|| parse_py_version(&String::from_utf8_lossy(&out.stdout)))?
}

/// The argv for `coli serve` (after the python3 program). The API key is NOT a parameter here —
/// it travels in `COLI_API_KEY`, never on the argv (the same rule as llama-server's key).
pub fn serve_args(launcher: &Path, model_dir: &Path, port: u16, alias: &str) -> Vec<String> {
    vec![
        launcher.display().to_string(),
        "serve".into(),
        "--model".into(),
        model_dir.display().to_string(),
        "--host".into(),
        "127.0.0.1".into(),
        "--port".into(),
        port.to_string(),
        "--model-id".into(),
        alias.into(),
    ]
}

/// Download (verified) and unpack the pinned release. Idempotent.
pub async fn install(models_dir: &Path, cancel: &AtomicBool) -> Result<PathBuf, String> {
    let dest = install_dir(models_dir);
    let client = models::download_client()?;
    if installed(models_dir) && std::env::var("CG_COLIBRI_DIR").is_err() {
        if !omp_dir(models_dir).join("libomp.dylib").is_file() {
            install_omp(&client, &dest, cancel).await?;
        }
        return Ok(dest);
    }
    let rt = runtimes_dir(models_dir);
    fs::create_dir_all(&rt).map_err(|e| e.to_string())?;
    let part = rt.join(format!("colibri-{VERSION}.tar.gz.part"));
    models::download_file(&client, ARCHIVE_URL, &part, ARCHIVE_SIZE, ARCHIVE_SHA256, cancel, &mut |_, _| {})
        .await
        .map_err(|e| match e {
            DlError::Cancelled => "cancelled".to_string(),
            DlError::Failed(m) => m,
        })?;
    unpack(&part, &dest)?;
    let _ = fs::remove_file(&part);
    install_omp(&client, &dest, cancel).await?;
    Ok(dest)
}

/// Fetch (verified) the pinned llvm-openmp package and unpack its `lib/` under `<runtime>/omp`.
/// A `.conda` is a zip holding a zstd tarball; macOS's bsdtar (libarchive 3.7) reads both.
async fn install_omp(client: &reqwest::Client, runtime: &Path, cancel: &AtomicBool) -> Result<(), String> {
    let part = runtime.with_extension("omp.conda.part");
    models::download_file(client, OMP_URL, &part, OMP_SIZE, OMP_SHA256, cancel, &mut |_, _| {})
        .await
        .map_err(|e| match e {
            DlError::Cancelled => "cancelled".to_string(),
            DlError::Failed(m) => m,
        })?;
    let outer = runtime.with_extension("omp.staging");
    let _ = fs::remove_dir_all(&outer);
    fs::create_dir_all(&outer).map_err(|e| e.to_string())?;
    let tar = |archive: &Path, into: &Path| -> Result<(), String> {
        let o = std::process::Command::new("/usr/bin/tar").arg("-xf").arg(archive).arg("-C").arg(into).output().map_err(|e| e.to_string())?;
        o.status.success().then_some(()).ok_or_else(|| String::from_utf8_lossy(&o.stderr).trim().to_string())
    };
    tar(&part, &outer)?;
    let inner = fs::read_dir(&outer)
        .map_err(|e| e.to_string())?
        .flatten()
        .map(|d| d.path())
        .find(|p| p.file_name().and_then(|n| n.to_str()).is_some_and(|n| n.starts_with("pkg-") && n.ends_with(".tar.zst")))
        .ok_or("the OpenMP package has no pkg-*.tar.zst")?;
    let omp = runtime.join("omp");
    let _ = fs::remove_dir_all(&omp);
    fs::create_dir_all(&omp).map_err(|e| e.to_string())?;
    tar(&inner, &omp)?;
    let _ = fs::remove_dir_all(&outer);
    let _ = fs::remove_file(&part);
    if !omp.join("lib/libomp.dylib").is_file() {
        return Err("the OpenMP package did not contain lib/libomp.dylib".into());
    }
    Ok(())
}

/// Unpack a VERIFIED archive into a staging dir, then one rename into place. /usr/bin/tar is
/// bsdtar, which refuses absolute paths and `..` members by default.
pub fn unpack(archive: &Path, dest: &Path) -> Result<(), String> {
    let staging = dest.with_extension("staging");
    let _ = fs::remove_dir_all(&staging);
    fs::create_dir_all(&staging).map_err(|e| e.to_string())?;
    let out = std::process::Command::new("/usr/bin/tar")
        .arg("-xzf")
        .arg(archive)
        .arg("-C")
        .arg(&staging)
        .output()
        .map_err(|e| format!("could not run tar: {e}"))?;
    if !out.status.success() {
        let _ = fs::remove_dir_all(&staging);
        return Err(format!("could not unpack Colibri: {}", String::from_utf8_lossy(&out.stderr).trim()));
    }
    if !staging.join("coli").is_file() {
        let _ = fs::remove_dir_all(&staging);
        return Err("the Colibri archive does not contain its `coli` launcher".into());
    }
    let _ = fs::remove_dir_all(dest);
    fs::rename(&staging, dest).map_err(|e| e.to_string())
}

#[derive(Serialize)]
pub struct ColibriStatus {
    pub version: &'static str,
    pub license: &'static str,
    pub installed: bool,
    /// The pinned OpenMP runtime the release's engines need (see OMP_URL).
    pub openmp: bool,
    pub openmp_license: &'static str,
    pub python3: Option<String>,
    pub dir: String,
}

#[tauri::command]
pub fn cg_colibri_status(state: tauri::State<'_, models::ModelManager>) -> ColibriStatus {
    ColibriStatus {
        version: VERSION,
        license: LICENSE,
        installed: installed(&state.dir),
        openmp: omp_dir(&state.dir).join("libomp.dylib").is_file(),
        openmp_license: OMP_LICENSE,
        python3: find_python3().map(|p| p.display().to_string()),
        dir: install_dir(&state.dir).display().to_string(),
    }
}

/// Fetch the pinned runtime. Refused unless the user turned on experimental runtimes.
#[tauri::command]
pub async fn cg_colibri_install(app: tauri::AppHandle) -> Result<ColibriStatus, String> {
    use tauri::Manager;
    let dir = app.state::<models::ModelManager>().dir.clone();
    if !crate::llm_server::read_settings(&dir).experimental {
        return Err("Turn on experimental runtimes first (Settings → AI → Experimental).".into());
    }
    install(&dir, &AtomicBool::new(false)).await?;
    Ok(cg_colibri_status(app.state::<models::ModelManager>()))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The Colibri gateway reads its key from `COLI_API_KEY`; nothing on the argv may carry one.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): appending `"--api-key".into(), "k".into()` to
    /// `serve_args` failed the first assertion.
    #[test]
    fn serve_args_bind_loopback_and_carry_no_key() {
        let a = serve_args(Path::new("/r/coli"), Path::new("/m/q36"), 4343, "qwen3.6-35b-a3b-colibri");
        assert!(!a.iter().any(|x| x.contains("key")), "{a:?}");
        assert_eq!(a[1], "serve");
        let h = a.iter().position(|x| x == "--host").unwrap();
        assert_eq!(a[h + 1], "127.0.0.1");
        let p = a.iter().position(|x| x == "--port").unwrap();
        assert_eq!(a[p + 1], "4343");
    }

    /// DELIBERATE-BREAK (applied, failed, restored): comparing only the major version
    /// (`v.0 >= 3`) accepted the 3.9 that macOS ships, which dies importing Colibri.
    #[test]
    fn python_older_than_3_10_is_not_good_enough() {
        assert_eq!(parse_py_version("3.9\n"), Some((3, 9)));
        assert_eq!(parse_py_version("3.13"), Some((3, 13)));
        assert_eq!(parse_py_version("garbage"), None);
        assert!(!new_enough((3, 9)));
        assert!(new_enough((3, 10)) && new_enough((3, 14)) && new_enough((4, 0)));
    }

    #[test]
    fn the_pin_is_a_full_digest_and_a_release_asset() {
        assert_eq!(OMP_SHA256.len(), 64);
        assert!(OMP_URL.contains("/osx-arm64/llvm-openmp-"));
        assert_eq!(ARCHIVE_SHA256.len(), 64);
        assert!(ARCHIVE_URL.contains(&format!("/releases/download/{VERSION}/")));
        assert!(ARCHIVE_URL.ends_with("macos-arm64.tar.gz"));
    }

    /// An archive without the launcher is refused and leaves nothing behind.
    #[test]
    fn unpacking_requires_the_launcher_and_is_all_or_nothing() {
        let d = std::env::temp_dir().join(format!("cg-colibri-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(d.join("src")).unwrap();
        fs::write(d.join("src/readme.txt"), b"x").unwrap();
        let tgz = d.join("a.tar.gz");
        assert!(std::process::Command::new("/usr/bin/tar").arg("-czf").arg(&tgz).arg("-C").arg(d.join("src")).arg(".").status().unwrap().success());
        let dest = d.join("out");
        assert!(unpack(&tgz, &dest).unwrap_err().contains("launcher"));
        assert!(!dest.exists() && !dest.with_extension("staging").exists());
        fs::write(d.join("src/coli"), b"#!/usr/bin/env python3\n").unwrap();
        assert!(std::process::Command::new("/usr/bin/tar").arg("-czf").arg(&tgz).arg("-C").arg(d.join("src")).arg(".").status().unwrap().success());
        unpack(&tgz, &dest).unwrap();
        assert!(dest.join("coli").is_file());
    }

    /// NOT a unit test: fetch + verify + unpack the real pinned release into CG_MODELS_DIR (or
    /// the app's models dir). `cargo test real_colibri_install -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn real_colibri_install() {
        let dir = std::env::var("CG_MODELS_DIR").map(PathBuf::from).unwrap_or_else(|_| {
            PathBuf::from(std::env::var("HOME").unwrap()).join("Library/Application Support/com.canongraph.desktop/models")
        });
        let p = tauri::async_runtime::block_on(install(&dir, &AtomicBool::new(false))).unwrap();
        println!("installed {} (python3: {:?})", p.display(), find_python3());
        assert!(installed(&dir));
    }
}
